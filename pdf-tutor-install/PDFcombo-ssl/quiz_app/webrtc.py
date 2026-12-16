import asyncio
import logging
import os
import secrets
from urllib.parse import urlparse

from aiortc import RTCConfiguration, RTCPeerConnection, RTCSessionDescription
from aiortc.mediastreams import MediaStreamError
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from quiz_app.db import connect


logger = logging.getLogger(__name__)
router = APIRouter(prefix="/webrtc", tags=["webrtc"])
peers = {}
frame_counts = {}
MAX_PEERS = 8
MAX_SECONDS = int(os.getenv("WEBRTC_MAX_SESSION_SECONDS", "180"))


class DisabledSTTAdapter:
    async def consume(self, frame, session_id):
        pass


class Offer(BaseModel):
    session_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    sdp: str = Field(min_length=1, max_length=65536)
    type: str


def check_origin(request: Request):
    origin = request.headers.get("origin", "")
    parsed = urlparse(origin)
    if parsed.scheme not in ("http", "https") or parsed.netloc != request.headers.get("host"):
        raise HTTPException(403, "Same-origin signaling is required.")


async def close_peer(token):
    item = peers.pop(token, None)
    frame_counts.pop(token, None)
    if item:
        await item.close()


async def close_all():
    await asyncio.gather(*(close_peer(token) for token in list(peers)))


async def expire(token):
    await asyncio.sleep(MAX_SECONDS)
    await close_peer(token)


@router.post("/offer")
async def offer(body: Offer, request: Request):
    check_origin(request)
    if body.type != "offer":
        raise HTTPException(422, "Expected a WebRTC offer.")
    db = connect()
    try:
        if not db.execute("SELECT 1 FROM sessions WHERE id=? AND finished=0", (body.session_id,)).fetchone():
            raise HTTPException(404, "Active quiz session not found.")
    finally:
        db.close()
    if len(peers) >= MAX_PEERS:
        raise HTTPException(429, "Too many microphone sessions.")
    peer = RTCPeerConnection(configuration=RTCConfiguration(iceServers=[]))
    token = secrets.token_urlsafe(32)
    peers[token] = peer
    frame_counts[token] = 0
    adapter = DisabledSTTAdapter()

    @peer.on("track")
    def on_track(track):
        if track.kind != "audio":
            return

        async def receive():
            try:
                while True:
                    frame = await track.recv()
                    if token in frame_counts:
                        frame_counts[token] += 1
                    await adapter.consume(frame, body.session_id)
            except MediaStreamError:
                pass
            except Exception:
                logger.exception("WebRTC audio processing failed")
                await close_peer(token)

        asyncio.create_task(receive())

    @peer.on("connectionstatechange")
    async def on_state_change():
        if peer.connectionState in ("failed", "closed", "disconnected"):
            await close_peer(token)

    try:
        await peer.setRemoteDescription(RTCSessionDescription(sdp=body.sdp, type=body.type))
        await peer.setLocalDescription(await peer.createAnswer())
    except Exception as error:
        await close_peer(token)
        logger.exception("WebRTC offer failed")
        raise HTTPException(422, "WebRTC negotiation failed.") from error
    asyncio.create_task(expire(token))
    return {"sdp": peer.localDescription.sdp, "type": peer.localDescription.type,
            "token": token, "stt": "disabled"}


@router.get("/{token}")
async def status(token: str, request: Request):
    check_origin(request)
    if token not in peers:
        raise HTTPException(404, "Microphone session not found.")
    return {"connection": peers[token].connectionState, "received_frames": frame_counts[token], "stt": "disabled"}


@router.delete("/{token}")
async def stop(token: str, request: Request):
    check_origin(request)
    if token not in peers:
        raise HTTPException(404, "Microphone session not found.")
    await close_peer(token)
    return {"stopped": True}
