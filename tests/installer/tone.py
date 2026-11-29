"""The installer's model-free Kokoro endpoint and its WAV check (stdlib only)."""

import argparse
import json
import math
import struct
import wave
from http.server import BaseHTTPRequestHandler, HTTPServer


RATE = 24_000
DURATION = 0.5
PCM = b"".join(
    struct.pack("<h", round(8000 * math.sin(2 * math.pi * 440 * i / RATE)))
    for i in range(int(RATE * DURATION))
)


class ToneServer(BaseHTTPRequestHandler):
    def do_POST(self):
        if self.path != "/v1/tts":
            self.send_error(404)
            return
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if (request.get("voice") != self.server.voice or not request.get("text", "").strip()
                or request.get("format") != "pcm_24k_16bit" or request.get("framed") is not True):
            self.send_error(400, "Expected a framed Kokoro request for the selected voice")
            return

        # Kokoro prefixes each segment with its PCM byte count and the end text offset.
        body = struct.pack("<II", len(PCM), len(request["text"])) + PCM
        self.send_response(200)
        self.send_header("Content-Type", "audio/pcm")
        self.send_header("X-Audio-Sample-Rate", str(RATE))
        self.send_header("X-Audio-Sample-Width", "16")
        self.send_header("X-Audio-Channels", "1")
        self.send_header("X-Audio-Framed", "1")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def check_wav(path):
    with wave.open(path, "rb") as wav:
        if wav.getsampwidth() != 2 or wav.getnchannels() != 1:
            raise ValueError(f"Expected mono 16-bit PCM, got {wav.getparams()}")
        pcm = wav.readframes(wav.getnframes())
        samples = [sample for (sample,) in struct.iter_unpack("<h", pcm)]
        duration = len(samples) / wav.getframerate()
    rms = math.sqrt(sum(s * s for s in samples) / len(samples)) if samples else 0
    evidence = f"{duration:.3f} s, RMS {rms:.1f}"
    if abs(duration - DURATION) > 0.025 or rms <= 0:
        raise ValueError(f"{evidence}, expected {DURATION} +/- 0.025 s and non-zero RMS")
    print(evidence)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--serve", metavar="VOICE_ID")
    mode.add_argument("--check-wav", metavar="PATH")
    args = parser.parse_args()
    if args.check_wav:
        check_wav(args.check_wav)
    else:
        with HTTPServer(("127.0.0.1", 7860), ToneServer) as server:
            server.voice = args.serve
            print("ready", flush=True)
            server.serve_forever()
