"""FastAPI entry point for question-tagging: API plus seven pages."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from question_tagging import __version__
from question_tagging.domain import ai_settings, store
from question_tagging.domain.engine import (
    CaseValidationError,
    GateRejected,
    PlanError,
    apply_edits,
    build_draft,
    confirm_review,
    run_agent_review,
    run_review,
)
from question_tagging.domain.model import ModelError

ROOT = Path(__file__).resolve().parents[2]
SAMPLE_PATH = ROOT / "examples" / "question-tagging-case.json"
TEMPLATES = Path(__file__).resolve().parents[1] / "templates"
STATIC = Path(__file__).resolve().parents[1] / "static"

app = FastAPI(title="题库标注", version=__version__)
app.mount("/static", StaticFiles(directory=str(STATIC)), name="static")
templates = Jinja2Templates(directory=str(TEMPLATES))


def db_path() -> Path:
    return store.db_path()


def _page(request: Request, name: str, title: str, **extra: Any) -> HTMLResponse:
    return templates.TemplateResponse(
        request=request,
        name=name,
        context={"title": title, "version": __version__, **extra},
    )


@app.get("/", response_class=HTMLResponse)
def landing(request: Request) -> HTMLResponse:
    return _page(request, "landing.html", "题库标注 · 知识点标签与歧义批注")


@app.get("/workbench", response_class=HTMLResponse)
def workbench(request: Request) -> HTMLResponse:
    return _page(request, "workbench.html", "工作台 · 题库标注")


@app.get("/detail/{review_id}", response_class=HTMLResponse)
def detail_page(request: Request, review_id: str) -> HTMLResponse:
    return _page(request, "detail.html", "批注详情 · 题库标注", review_id=review_id)


@app.get("/method", response_class=HTMLResponse)
def method(request: Request) -> HTMLResponse:
    return _page(request, "method.html", "标注方法 · 题库标注")


@app.get("/assistant", response_class=HTMLResponse)
def assistant(request: Request) -> HTMLResponse:
    return _page(request, "assistant.html", "模型助手 · 题库标注")


@app.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request) -> HTMLResponse:
    return _page(request, "settings.html", "模型设置 · 题库标注")


@app.get("/about", response_class=HTMLResponse)
def about(request: Request) -> HTMLResponse:
    return _page(request, "about.html", "可靠性 · 题库标注")


def _load(review_id: str) -> dict[str, Any]:
    conn = store.connect(db_path())
    try:
        review = store.get_review(conn, review_id)
    finally:
        conn.close()
    if review is None:
        raise HTTPException(status_code=404, detail="批注不存在")
    return review


@app.post("/intake")
def intake(case: dict[str, Any]) -> dict[str, Any]:
    try:
        return build_draft(case)
    except CaseValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/reviews")
def create_review(case: dict[str, Any]) -> dict[str, Any]:
    try:
        review = run_review(case)
    except CaseValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (ModelError, GateRejected) as exc:
        raise HTTPException(status_code=502, detail=f"模型失败或门禁未通过：{exc}") from exc
    conn = store.connect(db_path())
    try:
        store.save_review(conn, review)
    finally:
        conn.close()
    return review


@app.post("/agent/reviews")
def create_agent_review(case: dict[str, Any]) -> dict[str, Any]:
    ai_settings.apply_env()
    try:
        review = run_agent_review(case)
    except CaseValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ModelError as exc:
        raise HTTPException(status_code=502, detail=f"模型失败：{exc}") from exc
    except GateRejected as exc:
        raise HTTPException(
            status_code=409,
            detail={"message": "模型输出未通过门禁", "failures": exc.report["failures"]},
        ) from exc
    except PlanError as exc:
        raise HTTPException(status_code=409, detail=f"规划被拒绝：{exc}") from exc
    conn = store.connect(db_path())
    try:
        store.save_review(conn, review)
    finally:
        conn.close()
    return review


@app.get("/reviews")
def list_reviews() -> list[dict[str, Any]]:
    conn = store.connect(db_path())
    try:
        return store.list_reviews(conn)
    finally:
        conn.close()


@app.get("/reviews/{review_id}")
def get_review(review_id: str) -> dict[str, Any]:
    return _load(review_id)


@app.get("/reviews/{review_id}/card", response_class=PlainTextResponse)
def get_card(review_id: str) -> str:
    return _load(review_id)["sheet_markdown"]


@app.post("/reviews/{review_id}/edits")
def edit_review(review_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    review = _load(review_id)
    try:
        edited = apply_edits(review, tags=payload.get("tags"))
    except (GateRejected, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    conn = store.connect(db_path())
    try:
        store.save_review(conn, edited)
    finally:
        conn.close()
    return edited


@app.post("/reviews/{review_id}/confirm")
def confirm(review_id: str) -> dict[str, Any]:
    review = _load(review_id)
    try:
        confirmed = confirm_review(review)
    except (ValueError, PlanError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    conn = store.connect(db_path())
    try:
        store.save_review(conn, confirmed)
    finally:
        conn.close()
    return confirmed


@app.get("/sample")
def sample() -> dict[str, Any]:
    return json.loads(SAMPLE_PATH.read_text(encoding="utf-8"))


@app.get("/api/settings")
def get_settings() -> dict[str, Any]:
    return ai_settings.settings_view()


@app.post("/api/settings")
def save_settings(payload: dict[str, Any]) -> dict[str, Any]:
    try:
        return ai_settings.save_settings(
            str(payload.get("base_url", "")),
            str(payload.get("model", "")),
            payload.get("api_key"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/api/settings/probe")
def probe_settings() -> dict[str, Any]:
    try:
        return ai_settings.probe_saved()
    except (ModelError, ValueError) as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post("/api/settings/clear-key")
def clear_key() -> dict[str, Any]:
    return ai_settings.clear_key()


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok", "version": __version__}
