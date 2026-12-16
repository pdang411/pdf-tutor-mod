import asyncio
import os
import socket
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
import uvicorn
from aiortc import AudioStreamTrack, RTCConfiguration, RTCPeerConnection, RTCSessionDescription

from deck_exchange import Deck, DeckCard, DeckSource, export_deck
from quiz_app.main import app


class WebRTCTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_audio_transport_to_disabled_adapter(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            deck = Deck(schema_version=1, deck_id="deck123", title="Test", created_at="now",
                        updated_at="now", source=DeckSource(),
                        cards=[DeckCard(card_id="card123", position=0, front="Q?", back="A")])
            export_deck(root / "shared", deck)
            with patch.dict(os.environ, {"QUIZ_DATABASE_PATH": str(root / "quiz.sqlite3"),
                                        "SHARED_FLASHCARD_DIR": str(root / "shared")}):
                sock = socket.socket()
                sock.bind(("127.0.0.1", 0))
                sock.listen(128)
                port = sock.getsockname()[1]
                base = f"http://127.0.0.1:{port}"
                server = uvicorn.Server(uvicorn.Config(app, log_level="error", lifespan="on"))
                task = asyncio.create_task(server.serve(sockets=[sock]))
                peer = RTCPeerConnection(configuration=RTCConfiguration(iceServers=[]))
                try:
                    for _ in range(100):
                        if server.started:
                            break
                        await asyncio.sleep(.05)
                    self.assertTrue(server.started)
                    async with httpx.AsyncClient(base_url=base, headers={"Origin": base}, timeout=10) as client:
                        self.assertEqual((await client.post("/api/import/deck123")).status_code, 200)
                        session = (await client.post("/api/sessions", json={"deck_id": "deck123"})).json()["id"]
                        peer.addTrack(AudioStreamTrack())
                        await peer.setLocalDescription(await peer.createOffer())
                        result = await client.post("/api/webrtc/offer", json={
                            "session_id": session, "sdp": peer.localDescription.sdp,
                            "type": peer.localDescription.type,
                        })
                        self.assertEqual(result.status_code, 200, result.text)
                        payload = result.json()
                        await peer.setRemoteDescription(RTCSessionDescription(sdp=payload["sdp"], type=payload["type"]))
                        frames = 0
                        for _ in range(100):
                            status = await client.get(f"/api/webrtc/{payload['token']}")
                            self.assertEqual(status.status_code, 200)
                            frames = status.json()["received_frames"]
                            if frames > 0:
                                break
                            await asyncio.sleep(.05)
                        self.assertGreater(frames, 0)
                        self.assertEqual(status.json()["stt"], "disabled")
                        self.assertEqual((await client.delete(f"/api/webrtc/{payload['token']}")).status_code, 200)
                finally:
                    await peer.close()
                    server.should_exit = True
                    await task


if __name__ == "__main__":
    unittest.main()
