"""Turn-based Twilio Media Streams bridge. Keep raw caller audio in memory only."""
import audioop
import base64
import io
import json
import os
import time
import uuid
import wave
from tempfile import TemporaryDirectory

import av
from flask import request
from flask_sock import Sock
from twilio.request_validator import RequestValidator

from app.api.telephony_routes import phone_turn, phone_decision
from app.providers.transcription import transcribe, SpeechUnavailable
from app.services.audio_service import AudioService
from app.services.company_service import company_service
from app.services.telephony_service import telephony_service

PATH = "/api/telephony/media-stream"


def playback(text):
    with TemporaryDirectory() as scratch:
        filename = AudioService(static_audio_dir=scratch).synthesize_to_file(text[:2500])
        if not filename:
            return b""
        converter = av.AudioResampler(format="s16", layout="mono", rate=8000)
        with av.open(filename) as source:
            pcm = bytearray()
            for frame in source.decode(audio=0):
                for block in converter.resample(frame):
                    pcm.extend(bytes(block.planes[0])[:block.samples * 2])
            for block in converter.resample(None):
                pcm.extend(bytes(block.planes[0])[:block.samples * 2])
        return audioop.lin2ulaw(bytes(pcm), 2)



def wav_bytes(pcm):
    target = io.BytesIO()
    with wave.open(target, "wb") as wav:
        wav.setparams((1, 2, 8000, 0, "NONE", "NONE"))
        wav.writeframes(bytes(pcm))
    return target.getvalue()


def valid_handshake(signature):
    origin = os.getenv("TWILIO_PUBLIC_URL", "").rstrip("/")
    secret = os.getenv("TWILIO_AUTH_TOKEN")
    if not signature or not secret or not origin.startswith("https://"):
        return False
    validator = RequestValidator(secret)
    return any(validator.validate(url + PATH + suffix, {}, signature)
               for url in (origin, origin.replace("https://", "wss://")) for suffix in ("", "/"))


def bridge(ws):
    call = stream = pending = waiting = None
    pcm = bytearray()
    silence = 0
    deadline = time.monotonic() + 900

    def say(text):
        nonlocal waiting
        output = playback(text)
        if not output:
            return False
        waiting = uuid.uuid4().hex
        for i in range(0, len(output), 8000):
            payload = base64.b64encode(output[i:i + 8000]).decode()
            ws.send(json.dumps({"event": "media", "streamSid": stream, "media": {"payload": payload}}))
        ws.send(json.dumps({"event": "mark", "streamSid": stream, "mark": {"name": waiting}}))
        return True

    while time.monotonic() < deadline:
        raw = ws.receive(timeout=30)
        if not raw:
            return
        frame = json.loads(raw)
        event = frame.get("event")
        if event == "connected":
            continue
        if event == "start" and not call:
            start = frame["start"]
            sid = start["callSid"]
            stream = start["streamSid"]
            expected = os.getenv("TWILIO_ACCOUNT_SID")
            if expected and start.get("accountSid") != expected:
                return
            call = telephony_service.call(sid)
            if not call or call["status"] != "in-progress" or call["direction"] not in ("inbound", "outbound"):
                return
            if not say(company_service.get_agent_config(call["company_id"]).greeting):
                return
            continue
        if not call or frame.get("streamSid") != stream or event == "stop":
            return
        if event == "mark" and frame["mark"]["name"] == waiting:
            waiting = None
        if pending and event == "dtmf":
            result = phone_decision(call, pending, frame["dtmf"].get("digit"))
            pending = None
            if not say(result):
                return
        if waiting or event != "media" or pending:
            continue
        data = base64.b64decode(frame["media"]["payload"], validate=True)
        samples = audioop.ulaw2lin(data, 2)
        quiet = audioop.rms(samples, 2) < 350
        if not pcm and quiet:
            continue
        pcm.extend(samples)
        silence = silence + len(data) if quiet else 0
        if silence < 5600 and len(pcm) < 16000 * 30:
            continue
        try:
            message, _ = transcribe(wav_bytes(pcm))
            response = phone_turn(call, message)
            pending = response.metadata.get("action_id")
            answer = response.text + (" Press 1 to confirm, or 2 to decline." if pending else "")
        except (ValueError, SpeechUnavailable):
            answer = "I could not transcribe that. Please repeat your question."
        pcm.clear()
        silence = 0
        if not say(answer):
            return


def install_stream(app):
    app.config["SOCK_SERVER_OPTIONS"] = {"max_message_size": 65536, "ping_interval": 20}
    sock = Sock(app)

    @app.before_request
    def authenticate_stream():
        if request.path == PATH and not valid_handshake(request.headers.get("X-Twilio-Signature")):
            return "Invalid stream signature", 403

    @sock.route(PATH)
    def media(ws):
        bridge(ws)
