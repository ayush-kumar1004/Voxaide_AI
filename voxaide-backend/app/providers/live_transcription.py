"""Bounded streaming recognition for an authenticated microphone recording."""
import asyncio
import base64
import json
import os
import re
from contextlib import AsyncExitStack
from queue import Empty, Full, Queue
from threading import Event, Thread

import aiohttp

from app.core.logging import logger

MODEL = "gemini-transcribe-live-1"
FINAL_TRANSCRIPT_WAIT = 0.55
ENDPOINT = ("wss://generativelanguage.googleapis.com/ws/"
            "google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent")


class LiveTranscription:
    def __init__(self, key, rate):
        self.key = key
        self.rate = rate
        self.frames = Queue(maxsize=36)
        self.cancelled = Event()
        self.finished = Event()
        self.buffer = bytearray()
        self.preview = ""
        self.result = None
        Thread(target=self.run, daemon=True).start()

    def offer(self, pcm):
        if self.cancelled.is_set() or self.finished.is_set():
            return
        self.buffer.extend(pcm)
        chunk_size = self.rate // 5  # 100 ms of 16-bit PCM
        try:
            while len(self.buffer) >= chunk_size:
                self.frames.put_nowait(bytes(self.buffer[:chunk_size]))
                del self.buffer[:chunk_size]
        except Full:
            self.close()

    def finish(self):
        if not self.cancelled.is_set() and not self.finished.is_set():
            try:
                if self.buffer:
                    self.frames.put_nowait(bytes(self.buffer))
                self.frames.put_nowait(None)
            except Full:
                self.close()
            # Bound the extra delay before batch recognition when Live stalls.
            if not self.cancelled.is_set() and not self.finished.wait(timeout=FINAL_TRANSCRIPT_WAIT):
                self.close()
                return None
        return self.result

    def close(self):
        self.cancelled.set()

    def run(self):
        try:
            asyncio.run(asyncio.wait_for(self.session(), timeout=96))
        except Exception as error:
            if not self.cancelled.is_set():
                logger.warning("Live transcription stream unavailable", failure=type(error).__name__)
        finally:
            self.finished.set()

    async def session(self):
        timeout = aiohttp.ClientTimeout(total=None, sock_connect=2)
        async with aiohttp.ClientSession(timeout=timeout) as client:
            async with AsyncExitStack() as stack:
                ws = await asyncio.wait_for(stack.enter_async_context(client.ws_connect(
                    ENDPOINT, params={"key": self.key}, max_msg_size=65536,
                    timeout=aiohttp.ClientWSTimeout(ws_close=0.5),
                )), timeout=3)
                await ws.send_json({"setup": {
                    "model": "models/" + MODEL,
                    "generationConfig": {"responseModalities": ["TEXT"]},
                    "inputAudioTranscription": {},
                    "realtimeInputConfig": {"automaticActivityDetection": {"disabled": True}},
                }})
                ready = await asyncio.wait_for(ws.receive(), timeout=2)
                if (ready.type not in (aiohttp.WSMsgType.TEXT, aiohttp.WSMsgType.BINARY)
                        or "setupComplete" not in json.loads(ready.data)):
                    logger.warning("Live transcription setup rejected", close_code=ws.close_code)
                    return
                ended = asyncio.Event()
                await ws.send_json({"realtimeInput": {"activityStart": {}}})
                sender = asyncio.create_task(self.send_frames(ws, ended))
                receiver = asyncio.create_task(self.read_transcript(ws, ended))
                try:
                    done, _ = await asyncio.wait((sender, receiver), return_when=asyncio.FIRST_COMPLETED)
                    for task in done:
                        task.result()
                    if sender in done and ended.is_set() and not self.cancelled.is_set():
                        await asyncio.wait_for(receiver, timeout=1.5)
                finally:
                    for task in (sender, receiver):
                        task.cancel()
                    await asyncio.gather(sender, receiver, return_exceptions=True)

    async def send_frames(self, ws, ended):
        while not self.cancelled.is_set():
            try:
                pcm = self.frames.get_nowait()
            except Empty:
                await asyncio.sleep(0.01)
                continue
            if pcm is None:
                ended.set()
                await ws.send_json({"realtimeInput": {"activityEnd": {}}})
                return
            await asyncio.wait_for(ws.send_json({"realtimeInput": {"audio": {
                "data": base64.b64encode(pcm).decode("ascii"), "mimeType": f"audio/pcm;rate={self.rate}",
            }}}), timeout=1)

    async def read_transcript(self, ws, ended):
        final = []
        language = ""
        async for frame in ws:
            if frame.type not in (aiohttp.WSMsgType.TEXT, aiohttp.WSMsgType.BINARY):
                continue
            content = json.loads(frame.data).get("serverContent", {})
            partial = content.get("interimInputTranscription", {}).get("text")
            if partial:
                self.preview = " ".join([*final, partial])[:4000]
            transcript = content.get("inputTranscription", {})
            if transcript.get("text"):
                final.append(transcript["text"].strip())
                self.preview = " ".join(final)[:4000]
                language = transcript.get("languageCode") or language
                if sum(map(len, final)) > 4000:
                    return
            if ended.is_set() and final and (transcript.get("text") or content.get("turnComplete")):
                text = " ".join(final).strip()
                if text:
                    code = language.split("-")[0].lower()
                    self.result = (text, code if re.fullmatch("[a-z]{2}", code)
                                   else "hi" if re.search(r"[\u0900-\u097f]", text) else "en")
                    self.finished.set()
                return


def open_live_transcription(rate):
    key = os.getenv("GEMINI_API_KEY")
    if os.getenv("LIVE_TRANSCRIPTION_MODEL") == MODEL and key and rate in (8000, 16000):
        return LiveTranscription(key, rate)
    return None
