"""
热格控制面：只回 title/summary/lines/table/report/ok，禁止把原始结构包甩给页面。

Topic-10 增补（早停终场听边）：
* GET  /api/early-face   读持久听边（early_short | early_full）
* POST /api/early-face   切换听边并原子落盘
* GET  /api/early        按当前听边跑早达标/未达标/普通对照矩阵
* POST /api/early        同上（供页面“重跑两档裁决”按钮）
"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from harness import early_stop, suite

app = FastAPI(title="热格", version="0.2.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# 除 title/summary/lines/table/report/ok 外的结构化灯态透传键。
_EXTRA_KEYS = ("face", "face_label", "axis", "aligned", "never_full", "final_form", "steps_run")


def ui_only(payload: dict) -> dict:
    out: dict[str, Any] = {
        "title": payload.get("title") or "",
        "summary": payload.get("summary") or "",
        "lines": list(payload.get("lines") or []),
    }
    if payload.get("table") is not None:
        out["table"] = payload["table"]
    if payload.get("report"):
        out["report"] = payload["report"]
    if "ok" in payload:
        out["ok"] = bool(payload["ok"])
    for key in _EXTRA_KEYS:
        if payload.get(key) is not None:
            out[key] = payload[key]
    return out


class EarlyFaceBody(BaseModel):
    face: str | None = None
    toggle: bool = False


@app.get("/api/health")
def health():
    return ui_only(
        {
            "title": "健康",
            "summary": "热格控制面可用",
            "lines": ["二维热传导格网观测就绪"],
            "ok": True,
        }
    )


@app.get("/api/grid")
def api_grid():
    return ui_only(suite.catalog_view())


@app.post("/api/profile")
def api_profile():
    return ui_only(suite.run_solve())


@app.get("/api/error")
def api_error():
    return ui_only(suite.error_view())


@app.get("/api/boundary")
def api_boundary():
    return ui_only(suite.boundary_view())


@app.get("/api/sources")
def api_sources():
    return ui_only(suite.sources_view())


@app.post("/api/memory")
def api_memory():
    return ui_only(suite.asan_view())


@app.post("/api/suite")
def api_suite():
    return ui_only(suite.suite_view())


@app.post("/api/dual")
def api_dual():
    return ui_only(suite.dual_slot_view())


@app.post("/api/batch")
def api_batch():
    return ui_only(suite.batch_fields_view())


@app.get("/api/guide")
def api_guide():
    return ui_only(suite.guide_view())


# ---- Topic-10：早停终场听边 ----------------------------------------------

@app.get("/api/early-face")
def api_early_face_get():
    """读当前持久听边（冷进程现读 harness/policies/early.active）。"""
    p = early_stop.face_payload()
    return {
        "face": p["face"],
        "face_label": p["face_label"],
        "axis": p["axis"],
        "source": p["source"],
        "faces": list(early_stop.FACES),
        "options": p["options"],
        "active_file": str(early_stop.ACTIVE_FILE),
    }


@app.post("/api/early-face")
def api_early_face_set(body: EarlyFaceBody):
    """切换听边并原子落盘；未知面令牌返回 400，不做静默切换。"""
    try:
        if body.toggle or body.face is None:
            slug = early_stop.toggle_face()
        else:
            slug = early_stop.set_face(body.face)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "ok": True,
        "face": slug,
        "face_label": early_stop.LABELS[slug],
        "axis": early_stop.AXES[slug],
        "active_file": str(early_stop.ACTIVE_FILE),
    }


@app.get("/api/early")
def api_early_get():
    return ui_only(suite.earlystop_view())


@app.post("/api/early")
def api_early_run():
    """早停听边裁决页：早达标/未达标/普通对照的形态·步数·样点互证载荷。"""
    return ui_only(suite.earlystop_view())
