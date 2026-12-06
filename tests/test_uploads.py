import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from pathlib import Path

import requests


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg and ffprobe required")
class UploadTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        video = Path(cls.temp.name) / "clip.mov"
        subprocess.run([
            "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=160x90:rate=25:duration=1",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-y", str(video),
        ], check=True)
        cls.data = video.read_bytes()
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        cls.url = f"http://127.0.0.1:{port}"
        cls.process = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "backend.app:app", "--host", "127.0.0.1", "--port", str(port)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        cls.client = requests.Session()
        cls.client.trust_env = False
        for _ in range(100):
            try:
                cls.client.get(f"{cls.url}/api/health", timeout=1).raise_for_status()
                break
            except requests.RequestException:
                time.sleep(.1)
        else:
            cls.process.terminate()
            cls.process.wait()
            cls.temp.cleanup()
            raise RuntimeError("The test backend failed to start.")

    @classmethod
    def tearDownClass(cls):
        cls.client.close()
        cls.process.terminate()
        cls.process.wait(timeout=10)
        cls.temp.cleanup()

    def setUp(self):
        self.upload_id = self.client.post(f"{self.url}/api/uploads", data=b"", timeout=5).json()["id"]
        self.clip_id = uuid.uuid4().hex

    def upload(self, content=None):
        return self.client.post(
            f"{self.url}/api/uploads/{self.upload_id}/clips/{self.clip_id}?extension=mov",
            data=self.data if content is None else content,
            headers={"content-type": "application/octet-stream"}, timeout=30,
        )

    def test_upload_retry_metadata_thumbnail_and_job_reuse(self):
        first = self.upload()
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(first.json()["width"], 160)
        self.assertEqual(self.upload().json(), first.json())
        self.assertEqual(self.upload(b"different").status_code, 409)
        base = f"{self.url}/api/uploads/{self.upload_id}/clips/{self.clip_id}"
        thumbnail = self.client.get(f"{base}/thumbnail", timeout=30)
        self.assertEqual(thumbnail.status_code, 200)
        self.assertEqual(thumbnail.headers["content-type"], "image/jpeg")
        self.assertEqual(self.client.get(f"{base}/preview", timeout=30).status_code, 200)
        response = self.client.post(f"{self.url}/api/jobs", data={
            "upload_id": self.upload_id, "clip_ids": f'["{self.clip_id}"]',
            "captions": "false", "smart_mistakes": "false",
        }, timeout=30)
        self.assertEqual(response.status_code, 202, response.text)
        job_id = response.json()["id"]
        self.assertEqual(self.client.delete(base, timeout=5).status_code, 200)
        for _ in range(100):
            status = self.client.get(f"{self.url}/api/jobs/{job_id}", timeout=5).json()
            if status["status"] in {"complete", "failed"}:
                break
            time.sleep(.1)
        self.assertEqual(status["status"], "complete", status)
        self.assertEqual(self.client.get(f"{self.url}/api/jobs/{job_id}/video", timeout=30).status_code, 200)

    def test_invalid_upload_can_be_retried_and_foreign_origin_is_rejected(self):
        self.assertEqual(self.upload(b"not video").status_code, 422)
        self.assertEqual(self.upload().status_code, 200)
        response = self.client.post(f"{self.url}/api/uploads", data=b"", headers={"origin": "https://example.com"}, timeout=5)
        self.assertEqual(response.status_code, 403)


if __name__ == "__main__":
    unittest.main()
