from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field
import requests

from ..services import piper_client

router = APIRouter(prefix="/voice", tags=["voice"])


class SynthesizeInput(BaseModel):
    text: str = Field(min_length=1, max_length=100000)
    voice: str | None = None
    speaker_id: int | None = Field(default=None, ge=0)
    length_scale: float | None = Field(default=None, gt=0, le=5)
    noise_scale: float | None = Field(default=None, ge=0, le=2)
    noise_w_scale: float | None = Field(default=None, ge=0, le=2)


@router.get("/health")
def voice_health():
    try:
        return piper_client.health()
    except requests.RequestException as error:
        raise HTTPException(503, "Piper service is unreachable.") from error


@router.get("/voices")
def voice_list():
    try:
        return piper_client.voices()
    except requests.RequestException as error:
        raise HTTPException(503, "Piper voice list is unavailable.") from error


@router.post("/synthesize")
def synthesize(body: SynthesizeInput):
    wav = piper_client.synthesize(
        body.text,
        voice=body.voice,
        speaker_id=body.speaker_id,
        length_scale=body.length_scale,
        noise_scale=body.noise_scale,
        noise_w_scale=body.noise_w_scale,
    )
    return Response(content=wav, media_type="audio/wav")
