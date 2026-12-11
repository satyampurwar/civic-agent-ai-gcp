"""Firestore ADK session service against the emulator."""

from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient
from google.adk.errors._stale_session_error import StaleSessionError
from google.adk.events.event import Event
from google.adk.events.event_actions import EventActions
from google.adk.sessions.base_session_service import GetSessionConfig
from google.cloud import firestore
from google.genai import types

from app.services.firestore_sessions import EVENTS, SESSIONS, FirestoreSessionService

APP = "app"


def service(project: str) -> FirestoreSessionService:
    return FirestoreSessionService(
        firestore.AsyncClient(project=project, database="sessions")
    )


def event(text: str, delta: dict | None = None, author: str = "user") -> Event:
    return Event(
        author=author,
        invocation_id="inv-1",
        content=types.Content(role="user", parts=[types.Part(text=text)]),
        actions=EventActions(state_delta=delta or {}),
    )


def run(coro):
    return asyncio.run(coro)


def test_events_and_state_persist_across_instances(emulator_project):
    async def go():
        first = service(emulator_project)
        session = await first.create_session(
            app_name=APP, user_id="user-a", state={"k": 1}
        )
        await first.append_event(
            session, event("hi", {"route": {"route": "knowledge"}, "temp:n": 1})
        )
        await first.append_event(session, event("there", {"trajectory": ["a", ["b"]]}))
        assert session.state["temp:n"] == 1

        loaded = await service(emulator_project).get_session(
            app_name=APP, user_id="user-a", session_id=session.id
        )
        return session, loaded

    session, loaded = run(go())
    assert [e.content.parts[0].text for e in loaded.events] == ["hi", "there"]
    assert [e.id for e in loaded.events] == [e.id for e in session.events]
    assert loaded.state == {
        "k": 1,
        "route": {"route": "knowledge"},
        "trajectory": ["a", ["b"]],
    }
    assert "temp:n" not in loaded.events[0].actions.state_delta
    assert loaded._storage_update_marker == "2"


def test_session_is_invisible_to_other_users_and_apps(emulator_project):
    async def go():
        sessions = service(emulator_project)
        session = await sessions.create_session(app_name=APP, user_id="user-a")
        other_user = await sessions.get_session(
            app_name=APP, user_id="user-b", session_id=session.id
        )
        other_app = await sessions.get_session(
            app_name="other", user_id="user-a", session_id=session.id
        )
        await sessions.delete_session(
            app_name=APP, user_id="user-b", session_id=session.id
        )
        still_there = await sessions.get_session(
            app_name=APP, user_id="user-a", session_id=session.id
        )
        return other_user, other_app, still_there

    other_user, other_app, still_there = run(go())
    assert other_user is None and other_app is None
    assert still_there is not None


def test_stale_writer_is_rejected_without_writing(emulator_project):
    async def go():
        sessions = service(emulator_project)
        session = await sessions.create_session(app_name=APP, user_id="user-a")
        copy_a = await sessions.get_session(
            app_name=APP, user_id="user-a", session_id=session.id
        )
        copy_b = await sessions.get_session(
            app_name=APP, user_id="user-a", session_id=session.id
        )
        await sessions.append_event(copy_a, event("first", {"x": 1}))
        with pytest.raises(StaleSessionError):
            await sessions.append_event(copy_b, event("second", {"x": 2}))
        return await sessions.get_session(
            app_name=APP, user_id="user-a", session_id=session.id
        )

    final = run(go())
    assert [e.content.parts[0].text for e in final.events] == ["first"]
    assert final.state == {"x": 1}


def test_list_filter_and_delete(emulator_project):
    async def go():
        sessions = service(emulator_project)
        a1 = await sessions.create_session(app_name=APP, user_id="user-a")
        await sessions.create_session(app_name=APP, user_id="user-a")
        await sessions.create_session(app_name=APP, user_id="user-b")
        for n in range(3):
            await sessions.append_event(a1, event(f"m{n}"))
        listed = await sessions.list_sessions(app_name=APP, user_id="user-a")
        everyone = await sessions.list_sessions(app_name=APP)
        recent = await sessions.get_session(
            app_name=APP,
            user_id="user-a",
            session_id=a1.id,
            config=GetSessionConfig(num_recent_events=2),
        )
        await sessions.delete_session(app_name=APP, user_id="user-a", session_id=a1.id)
        gone = await sessions.get_session(
            app_name=APP, user_id="user-a", session_id=a1.id
        )
        db = firestore.AsyncClient(project=emulator_project, database="sessions")
        leftover = [
            d
            async for d in db.collection(SESSIONS)
            .document(a1.id)
            .collection(EVENTS)
            .stream()
        ]
        return listed, everyone, recent, gone, leftover

    listed, everyone, recent, gone, leftover = run(go())
    assert len(listed.sessions) == 2 and all(s.events == [] for s in listed.sessions)
    assert len(everyone.sessions) == 3
    assert [e.content.parts[0].text for e in recent.events] == ["m1", "m2"]
    assert gone is None and leftover == []


@pytest.mark.parametrize("state", [{"app:theme": "x"}, {"user:lang": "en"}])
def test_shared_state_scopes_are_rejected(emulator_project, state):
    with pytest.raises(ValueError, match="not supported"):
        run(
            service(emulator_project).create_session(
                app_name=APP, user_id="u", state=state
            )
        )


def test_duplicate_session_id_is_rejected(emulator_project):
    from google.adk.errors.already_exists_error import AlreadyExistsError

    async def go():
        sessions = service(emulator_project)
        await sessions.create_session(
            app_name=APP, user_id="user-a", session_id="fixed-id"
        )
        await sessions.create_session(
            app_name=APP, user_id="user-b", session_id="fixed-id"
        )

    with pytest.raises(AlreadyExistsError):
        run(go())


def test_chat_api_continues_session_after_restart(monkeypatch, emulator_project):
    from unit.scripted import ScriptedModel, install

    from app import main
    from app.agents import nodes

    for marker in main.CLOUD_MARKERS:
        monkeypatch.delenv(marker, raising=False)
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.setenv("SESSION_BACKEND", "firestore")
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", emulator_project)
    monkeypatch.setenv("SESSION_DB", "sessions")
    install(monkeypatch, ScriptedModel({"route": "unsupported"}))
    user_a = {"X-Test-User": "local-test-user-a"}

    with TestClient(main.app) as client:
        first = client.post("/chat", json={"message": "hello"}, headers=user_a).json()
    assert first["answer"] == nodes.UNSUPPORTED_MESSAGE

    with TestClient(main.app) as client:
        body = {"message": "again", "session_id": first["session_id"]}
        second = client.post("/chat", json=body, headers=user_a)
        stolen = client.post(
            "/chat", json=body, headers={"X-Test-User": "local-test-user-b"}
        )
    assert second.status_code == 200
    assert second.json()["session_id"] == first["session_id"]
    assert stolen.status_code == 404
    assert stolen.json()["error"] == "session_not_found"

    async def stored():
        return await service(emulator_project).get_session(
            app_name="app", user_id="local-test-user-a", session_id=first["session_id"]
        )

    session = run(stored())
    user_texts = [
        e.content.parts[0].text
        for e in session.events
        if e.author == "user" and e.content
    ]
    assert user_texts == ["hello", "again"]
