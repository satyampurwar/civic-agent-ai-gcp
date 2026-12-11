"""ADK session service backed by the Firestore `sessions` named database.

`sessions/{session_id}` holds the owner (app name and user ID), the
session-scoped state and a revision counter; `sessions/{session_id}/events`
holds one document per event, named by revision so they sort in order.
Event and state bodies are stored as JSON text: Firestore rejects arrays of
arrays and some map keys that ADK events can contain.

Each append is one transaction that checks the caller's revision, so a writer
holding an outdated session gets StaleSessionError instead of overwriting
newer state. A session is visible only to the user that created it.
`app:` and `user:` state scopes are not supported. Every document carries an
`expire_at` time for an optional Firestore TTL policy.
"""

from __future__ import annotations

import json
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from google.adk.errors._stale_session_error import StaleSessionError
from google.adk.errors.already_exists_error import AlreadyExistsError
from google.adk.errors.session_not_found_error import SessionNotFoundError
from google.adk.events.event import Event
from google.adk.sessions import _session_util
from google.adk.sessions.base_session_service import (
    BaseSessionService,
    GetSessionConfig,
    ListSessionsResponse,
)
from google.adk.sessions.session import Session
from google.api_core.exceptions import AlreadyExists
from google.cloud import firestore

SESSIONS = "sessions"
EVENTS = "events"
DEFAULT_TTL_DAYS = 7


def _scoped_session_state(delta: dict[str, Any]) -> dict[str, Any]:
    scopes = _session_util.extract_state_delta(delta)
    if scopes["app"] or scopes["user"]:
        raise ValueError("app: and user: state scopes are not supported")
    return _session_util.make_json_safe_state(scopes["session"])


class FirestoreSessionService(BaseSessionService):
    def __init__(
        self,
        client: firestore.AsyncClient,
        ttl: timedelta = timedelta(days=DEFAULT_TTL_DAYS),
    ):
        self._db = client
        self._ttl = ttl

    def _expire_at(self) -> datetime:
        return datetime.now(UTC) + self._ttl

    def _ref(self, session_id: str) -> firestore.AsyncDocumentReference:
        return self._db.collection(SESSIONS).document(session_id)

    @staticmethod
    def _session(data: dict[str, Any], session_id: str, events: list[Event]) -> Session:
        session = Session(
            app_name=data["app_name"],
            user_id=data["user_id"],
            id=session_id,
            state=json.loads(data["state_json"]),
            events=events,
            last_update_time=data["last_update_time"],
        )
        session._storage_update_marker = str(data["revision"])
        return session

    async def create_session(
        self,
        *,
        app_name: str,
        user_id: str,
        state: dict[str, Any] | None = None,
        session_id: str | None = None,
    ) -> Session:
        session_id = (session_id or "").strip() or uuid.uuid4().hex
        data = {
            "app_name": app_name,
            "user_id": user_id,
            "state_json": json.dumps(_scoped_session_state(state or {})),
            "revision": 0,
            "last_update_time": time.time(),
            "expire_at": self._expire_at(),
        }
        try:
            await self._ref(session_id).create(data)
        except AlreadyExists as exc:
            raise AlreadyExistsError(
                f"Session with id {session_id} already exists."
            ) from exc
        return self._session(data, session_id, [])

    async def get_session(
        self,
        *,
        app_name: str,
        user_id: str,
        session_id: str,
        config: GetSessionConfig | None = None,
    ) -> Session | None:
        ref = self._ref(session_id.strip())
        snap = await ref.get()
        if not snap.exists:
            return None
        data = snap.to_dict()
        if data["app_name"] != app_name or data["user_id"] != user_id:
            return None
        events = [
            Event.model_validate_json(doc.get("event_json"))
            async for doc in ref.collection(EVENTS).order_by("revision").stream()
        ]
        if config and config.after_timestamp is not None:
            events = [e for e in events if e.timestamp >= config.after_timestamp]
        if config and config.num_recent_events is not None:
            events = (
                events[-config.num_recent_events :] if config.num_recent_events else []
            )
        return self._session(data, ref.id, events)

    async def list_sessions(
        self, *, app_name: str, user_id: str | None = None
    ) -> ListSessionsResponse:
        query = self._db.collection(SESSIONS).where(
            filter=firestore.FieldFilter("app_name", "==", app_name)
        )
        if user_id is not None:
            query = query.where(filter=firestore.FieldFilter("user_id", "==", user_id))
        sessions = [
            self._session(doc.to_dict(), doc.id, []) async for doc in query.stream()
        ]
        sessions.sort(key=lambda s: (s.last_update_time, s.user_id, s.id))
        return ListSessionsResponse(sessions=sessions)

    async def delete_session(
        self, *, app_name: str, user_id: str, session_id: str
    ) -> None:
        ref = self._ref(session_id.strip())
        snap = await ref.get()
        if not snap.exists:
            return
        data = snap.to_dict()
        if data["app_name"] != app_name or data["user_id"] != user_id:
            return
        batch = self._db.batch()
        async for doc in ref.collection(EVENTS).stream():
            batch.delete(doc.reference)
        batch.delete(ref)
        await batch.commit()

    async def append_event(self, session: Session, event: Event) -> Event:
        if event.partial:
            return event
        self._apply_temp_state(session, event)
        event = self._trim_temp_delta_state(event)
        delta = _scoped_session_state(
            event.actions.state_delta
            if event.actions and event.actions.state_delta
            else {}
        )
        ref = self._ref(session.id)
        expected = session._storage_update_marker
        event_json = event.model_dump_json(exclude_none=True)
        expire_at = self._expire_at()

        @firestore.async_transactional
        async def write(transaction: firestore.AsyncTransaction) -> int:
            snap = await ref.get(transaction=transaction)
            if not snap.exists:
                raise SessionNotFoundError(f"Session {session.id} not found.")
            data = snap.to_dict()
            if (
                data["app_name"] != session.app_name
                or data["user_id"] != session.user_id
            ):
                raise SessionNotFoundError(f"Session {session.id} not found.")
            if str(data["revision"]) != expected:
                raise StaleSessionError("The session was modified by another writer.")
            revision = data["revision"] + 1
            transaction.create(
                ref.collection(EVENTS).document(f"{revision:08d}"),
                {
                    "revision": revision,
                    "event_id": event.id,
                    "timestamp": event.timestamp,
                    "event_json": event_json,
                    "expire_at": expire_at,
                },
            )
            transaction.update(
                ref,
                {
                    "state_json": json.dumps(json.loads(data["state_json"]) | delta),
                    "revision": revision,
                    "last_update_time": event.timestamp,
                    "expire_at": expire_at,
                },
            )
            return revision

        revision = await write(self._db.transaction())
        session._storage_update_marker = str(revision)
        session.last_update_time = event.timestamp
        return self._commit_event_to_session(session, event)
