"""Production cryptographic authentication & authoritative staff role resolution.

Verification priority:
1. Cloud IAP signed JWT (`X-Goog-IAP-JWT-Assertion`) verified against `IAP_AUDIENCE`.
2. Firebase Auth / Google OIDC Bearer JWT (`Authorization: Bearer <jwt>`) verified
   against `FIREBASE_PROJECT_ID` or `OIDC_AUDIENCE`.
3. Authoritative role & clinic lookup from server-only Firestore `staff_directory/{uid}`
   (so roles/clinics are never trusted from mutable client headers).
4. Explicitly gated local/demo dev headers (`SESSION_STATE_ALLOW_DEV_HEADERS=true`).
"""

from __future__ import annotations

import asyncio
import os
from typing import Any, Mapping, Optional

from .models import ActorContext, ActorRole
from .security import SecurityPolicyError, extract_actor_from_headers

_IAP_CERTS_URL = "https://www.gstatic.com/iap/verify/public_key"


class StaffDirectory:
    """Server-side authoritative mapping from verified `uid` -> (clinic_id, role, display_name)."""

    async def lookup(self, uid: str) -> Optional[dict[str, Any]]:
        return None


class InMemoryStaffDirectory(StaffDirectory):
    """In-memory staff directory for local testing and unit tests."""

    def __init__(self, records: Optional[dict[str, dict[str, Any]]] = None) -> None:
        self._records = dict(records or {})

    async def lookup(self, uid: str) -> Optional[dict[str, Any]]:
        return self._records.get(uid)


class FirestoreStaffDirectory(StaffDirectory):
    """Reads authoritative staff roles from server-only `staff_directory/{uid}`."""

    def __init__(
        self,
        *,
        project: Optional[str] = None,
        database: str = "(default)",
        client: Optional[Any] = None,
    ) -> None:
        if client is not None:
            self._db = client
        else:
            from google.cloud import firestore

            self._db = firestore.AsyncClient(
                project=(
                    project
                    or os.environ.get("FIRESTORE_PROJECT_ID")
                    or os.environ.get("GCP_PROJECT_ID")
                    or os.environ.get("GOOGLE_CLOUD_PROJECT")
                ),
                database=database or os.environ.get("FIRESTORE_DATABASE", "(default)"),
            )

    async def lookup(self, uid: str) -> Optional[dict[str, Any]]:
        snap = await self._db.collection("staff_directory").document(uid).get()
        if not snap.exists:
            return None
        data = snap.to_dict() or {}
        if data.get("active") is False:
            raise SecurityPolicyError(f"Staff account '{uid}' is deactivated.")
        return data


def _verify_iap_jwt_sync(assertion: str, audience: str) -> dict[str, Any]:
    from google.auth.transport import requests as google_requests
    from google.oauth2 import id_token

    req = google_requests.Request()
    return id_token.verify_token(
        assertion,
        req,
        audience=audience,
        certs_url=_IAP_CERTS_URL,
    )


def _verify_firebase_jwt_sync(token: str, project_id: str) -> dict[str, Any]:
    from google.auth.transport import requests as google_requests
    from google.oauth2 import id_token

    req = google_requests.Request()
    return id_token.verify_firebase_token(token, req, audience=project_id)


def _verify_google_oidc_jwt_sync(token: str, audience: str) -> dict[str, Any]:
    from google.auth.transport import requests as google_requests
    from google.oauth2 import id_token

    req = google_requests.Request()
    return id_token.verify_oauth2_token(token, req, audience=audience)


async def authenticate_request(
    headers: Mapping[str, str],
    *,
    staff_directory: Optional[StaffDirectory] = None,
    allow_dev_headers: Optional[bool] = None,
) -> ActorContext:
    """Authenticate an incoming HTTP request and return an immutable ActorContext."""
    norm = {k.lower(): v.strip() for k, v in headers.items()}

    # 1. Cryptographically verify Cloud IAP JWT when IAP_AUDIENCE is configured
    iap_jwt = norm.get("x-goog-iap-jwt-assertion")
    iap_audience = os.environ.get("IAP_AUDIENCE", "").strip()
    if iap_jwt and iap_audience:
        try:
            claims = await asyncio.to_thread(_verify_iap_jwt_sync, iap_jwt, iap_audience)
        except Exception as exc:
            raise SecurityPolicyError(f"Invalid Cloud IAP JWT assertion: {exc}") from exc
        return await _actor_from_claims(
            claims, auth_source="cloud_iap_jwt", staff_directory=staff_directory
        )

    # 2. Cryptographically verify Bearer JWT (Firebase Auth or Google OIDC)
    auth_header = norm.get("authorization", "")
    if auth_header.lower().startswith("bearer "):
        token = auth_header[7:].strip()
        firebase_proj = os.environ.get("FIREBASE_PROJECT_ID", "").strip()
        oidc_aud = os.environ.get("OIDC_AUDIENCE", "").strip()
        if firebase_proj:
            try:
                claims = await asyncio.to_thread(
                    _verify_firebase_jwt_sync, token, firebase_proj
                )
            except Exception as exc:
                raise SecurityPolicyError(f"Invalid Firebase ID token: {exc}") from exc
            return await _actor_from_claims(
                claims, auth_source="firebase_jwt", staff_directory=staff_directory
            )
        if oidc_aud:
            try:
                claims = await asyncio.to_thread(
                    _verify_google_oidc_jwt_sync, token, oidc_aud
                )
            except Exception as exc:
                raise SecurityPolicyError(f"Invalid OIDC Bearer token: {exc}") from exc
            return await _actor_from_claims(
                claims, auth_source="oidc_jwt", staff_directory=staff_directory
            )
        raise SecurityPolicyError(
            "Bearer token supplied but neither FIREBASE_PROJECT_ID nor OIDC_AUDIENCE is configured."
        )

    # 3. Fallback to header-based IAP (behind verified Cloud Run LB) or explicitly gated dev headers
    return extract_actor_from_headers(headers, allow_dev_headers=allow_dev_headers)


async def _actor_from_claims(
    claims: Mapping[str, Any],
    *,
    auth_source: str,
    staff_directory: Optional[StaffDirectory],
) -> ActorContext:
    uid = str(claims.get("sub") or claims.get("user_id") or "").strip()
    if not uid:
        raise SecurityPolicyError("Verified token is missing 'sub' subject claim.")

    email = str(claims.get("email") or "")
    staff_rec = await staff_directory.lookup(uid) if staff_directory else None

    clinic_id = (
        (staff_rec or {}).get("clinic_id")
        or claims.get("clinic_id")
        or os.environ.get("DEFAULT_CLINIC_ID", "")
    )
    role_val = (
        (staff_rec or {}).get("role")
        or claims.get("role")
        or os.environ.get("DEFAULT_STAFF_ROLE", "")
    )
    display_name = (
        (staff_rec or {}).get("display_name")
        or claims.get("name")
        or (email.split("@")[0] if email else uid)
    )

    if not clinic_id or not role_val:
        raise SecurityPolicyError(
            f"Verified user '{uid}' has no assigned clinic_id/role in staff_directory or JWT claims."
        )

    try:
        role = ActorRole(str(role_val))
    except ValueError as exc:
        raise SecurityPolicyError(f"Unsupported role '{role_val}' for user '{uid}'.") from exc

    return ActorContext(
        actor_id=uid,
        display_name=str(display_name),
        role=role,
        clinic_id=str(clinic_id),
        auth_source=auth_source,
    )
