from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.services.study import StudyAssistantService
from app.utils.response import ResponseWrapper as R


router = APIRouter()


class StudyChatRequest(BaseModel):
    task_id: str
    at_seconds: float = Field(default=0, ge=0)
    question: str = Field(min_length=1, max_length=4000)
    provider_id: str = ""
    model_name: str = ""
    transcript_context: list[dict[str, Any]] = Field(default_factory=list)
    current_chapter: dict[str, Any] | None = None
    chapter_outline: list[dict[str, Any]] = Field(default_factory=list)
    note_context: list[dict[str, Any]] = Field(default_factory=list)
    conversation: list[dict[str, Any]] = Field(default_factory=list)
    frame_data_url: str = ""


class StudyFrameRequest(BaseModel):
    task_id: str
    at_seconds: float = Field(default=0, ge=0)
    platform: str = ""
    source_url: str = ""
    local_video_path: str = ""


@router.get("/study_options")
def study_options():
    try:
        return R.success(data={"models": StudyAssistantService.model_options()})
    except Exception as error:
        return R.error(msg=str(error))


@router.post("/study_chat")
def study_chat(data: StudyChatRequest):
    try:
        return R.success(data=StudyAssistantService.chat(data.model_dump()))
    except Exception as error:
        return R.error(msg=str(error))


@router.post("/study_frame")
def study_frame(data: StudyFrameRequest):
    try:
        return R.success(data=StudyAssistantService.capture_frame(data.model_dump()))
    except Exception as error:
        return R.error(msg=str(error))
