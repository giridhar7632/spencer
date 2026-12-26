from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.modules.users.deps import AuthenticatedUser
from app.modules.voice.extractor import VoiceExtractor
from app.modules.voice.schemas import VoiceExtractIn, VoiceExtractOut
from app.modules.voice.service import VoiceService

router = APIRouter(prefix="/voice", tags=["voice"])

SessionDep = Annotated[AsyncSession, Depends(get_session)]


def get_extractor(request: Request) -> VoiceExtractor:
    extractor: VoiceExtractor = request.app.state.voice_extractor
    return extractor


@router.post(
    "/extract",
    response_model=VoiceExtractOut,
    responses={
        429: {"description": "Daily voice limit reached (VOICE_QUOTA_EXCEEDED)"},
        502: {"description": "The model's answer was unusable (VOICE_BAD_OUTPUT)"},
        503: {"description": "VOICE_UNAVAILABLE (retry later) or VOICE_NOT_CONFIGURED"},
    },
)
async def extract(
    body: VoiceExtractIn,
    request: Request,
    user: AuthenticatedUser,
    session: SessionDep,
    extractor: Annotated[VoiceExtractor, Depends(get_extractor)],
) -> VoiceExtractOut:
    """Turns a transcript into proposals for review. Saves nothing and never logs the text."""
    quota = request.app.state.settings.voice_daily_quota
    return await VoiceService(session, extractor, quota).extract(user, body)
