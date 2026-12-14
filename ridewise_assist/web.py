"""Flask web application and REST API for RideWise Assist."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from flask import Flask, jsonify, render_template, request

from ridewise_assist import db
from ridewise_assist.assistant import RideWiseAssistant
from ridewise_assist.config import BASE_DIR, get_settings
from ridewise_assist.llm_client import LLMUnavailableError


def create_app(assistant: RideWiseAssistant | None = None) -> Flask:
    """Create and configure the Flask application."""
    app = Flask(
        __name__,
        template_folder=str(Path(BASE_DIR) / "templates"),
    )
    app.config["JSON_SORT_KEYS"] = False
    assist = assistant or RideWiseAssistant()
    app.extensions["ridewise_assistant"] = assist

    @app.get("/")
    def index() -> str:
        return render_template("index.html")

    @app.get("/api/health")
    def health() -> Any:
        settings = get_settings()
        db_ok = True
        try:
            conn = db.open_readonly_connection()
            conn.execute("SELECT 1").fetchone()
            conn.close()
        except Exception:
            db_ok = False

        key_set = bool(
            settings.openai_api_key
            and settings.openai_api_key != "your-neostats-api-key-here"
        )
        return jsonify(
            {
                "status": "ok" if db_ok else "degraded",
                "db_ok": db_ok,
                "llm_configured": key_set,
                "model": settings.openai_model,
                "policy_documents": assist.policy_index.documents,
                "policy_chunks": len(assist.policy_index.chunks),
            }
        )

    @app.post("/api/session")
    def start_session() -> Any:
        payload = request.get_json(silent=True) or {}
        role = str(payload.get("role", "")).strip()
        customer_id = payload.get("customer_id")
        try:
            session = assist.create_session(role=role, customer_id=customer_id)
        except ValueError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400

        return jsonify(
            {
                "ok": True,
                "session_id": session.context.session_id,
                "role": session.context.role.value,
                "customer_id": session.context.customer_id,
                "customer_meta": session.customer_meta,
            }
        )

    @app.post("/api/chat")
    def chat() -> Any:
        payload = request.get_json(silent=True) or {}
        session_id = str(payload.get("session_id", "")).strip()
        message = str(payload.get("message", "")).strip()

        if not session_id:
            return jsonify({"ok": False, "error": "session_id is required."}), 400
        if not message:
            return jsonify({"ok": False, "error": "message cannot be empty."}), 400

        try:
            result = assist.chat(session_id=session_id, user_message=message)
            return jsonify({"ok": True, **result})
        except KeyError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 404
        except ValueError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400
        except LLMUnavailableError as exc:
            return (
                jsonify(
                    {
                        "ok": False,
                        "error_type": "llm_unavailable",
                        "error": exc.user_message,
                    }
                ),
                503,
            )

    @app.post("/api/policies/reload")
    def reload_policies() -> Any:
        assist.policy_index.reload()
        return jsonify(
            {
                "ok": True,
                "policy_documents": assist.policy_index.documents,
                "policy_chunks": len(assist.policy_index.chunks),
            }
        )

    return app
