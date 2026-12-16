"""Discord webhook updates (optional).

Paste a webhook URL in Settings (Discord: Server Settings > Integrations >
Webhooks > New Webhook > Copy Webhook URL). Messages are sent in the
background so the macro never waits for Discord.
"""
import json
import queue
import threading
import time
import urllib.request
import uuid

import cv2

from . import VERSION
from .config import log

COLOURS = {"info": 0xF2A900, "good": 0x3BA55D, "warn": 0xFAA61A, "bad": 0xED4245}


class Discord:
    def __init__(self, settings):
        self.S = settings
        self.q = queue.Queue(maxsize=50)
        threading.Thread(target=self._worker, daemon=True).start()

    @property
    def on(self):
        url = (self.S.get("webhook_url") or "").strip()
        return bool(url) and url.startswith("https://") and "/api/webhooks/" in url

    def send(self, text, kind="info", image=None, force=False, title=None, fields=None):
        """image: a BGR picture (numpy) to attach, or None."""
        if not (self.on or force):
            return
        if image is not None and not self.S.get("webhook_screenshots", True):
            image = None
        try:
            self.q.put_nowait((text, kind, image, title, fields))
        except queue.Full:
            pass

    def _worker(self):
        while True:
            text, kind, image, title, fields = self.q.get()
            try:
                self._post(text, kind, image, title, fields)
            except Exception as e:
                log("Discord message failed: %s" % e)
            time.sleep(1.0)      # stay well under Discord's limits

    def _post(self, text, kind, image, title=None, fields=None):
        url = self.S.get("webhook_url", "").strip()
        embed = {"description": text, "color": COLOURS.get(kind, COLOURS["info"]),
                 "footer": {"text": "BeeLine %s" % VERSION}, "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()) + "Z"}
        if title:
            embed["title"] = title
        if fields:
            embed["fields"] = [{"name": n, "value": v[:1000], "inline": True} for n, v in fields]
        if not text:
            embed.pop("description")
        payload = {"username": "BeeLine", "embeds": [embed]}
        headers = {"User-Agent": "BeeLine/%s" % VERSION}
        if image is None:
            body = json.dumps(payload).encode()
            headers["Content-Type"] = "application/json"
        else:
            h, w = image.shape[:2]
            if w > 1280:
                image = cv2.resize(image, (1280, int(h * 1280 / w)), interpolation=cv2.INTER_AREA)
            ok, jpg = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 80])
            embed["image"] = {"url": "attachment://screen.jpg"}
            boundary = uuid.uuid4().hex
            parts = [
                b"--" + boundary.encode(),
                b'Content-Disposition: form-data; name="payload_json"',
                b"Content-Type: application/json", b"", json.dumps(payload).encode(),
                b"--" + boundary.encode(),
                b'Content-Disposition: form-data; name="files[0]"; filename="screen.jpg"',
                b"Content-Type: image/jpeg", b"", jpg.tobytes(),
                b"--" + boundary.encode() + b"--", b"",
            ]
            body = b"\r\n".join(parts)
            headers["Content-Type"] = "multipart/form-data; boundary=" + boundary
        req = urllib.request.Request(url, data=body, headers=headers, method="POST")
        for attempt in range(3):
            try:
                with urllib.request.urlopen(req, timeout=15) as r:
                    r.read()
                return
            except urllib.error.HTTPError as e:
                if e.code == 429:            # Discord says slow down
                    try:
                        wait = float(json.loads(e.read().decode()).get("retry_after", 2))
                    except Exception:
                        wait = 2
                    time.sleep(min(30, wait))
                    continue
                raise
