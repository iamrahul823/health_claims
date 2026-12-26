"""AI models that run on our own computer with llama.cpp. No text or picture leaves this server.

A small graphics card holds only one model, so the models take turns: see Card.
"""
import http.client
import json
import os
import secrets
import socket
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path


class ModelError(Exception):
    pass


class Card:
    """One graphics card. A model that wants it waits, and the model that used it before is unloaded."""
    def __init__(self):
        self.lock, self.holder = threading.RLock(), None

    @contextmanager
    def use(self, model=None, wait=600):
        """With no model: only keep the turn, so that no other model comes between the pages of one claim."""
        if not self.lock.acquire(timeout=wait):
            raise ModelError("Another task is using the AI model")
        try:
            if model is not None and self.holder is not model:
                if self.holder is not None and os.environ.get("STARR_ONE_MODEL_AT_A_TIME", "1") == "1":
                    self.holder.stop()
                self.holder = model
            yield
        finally:
            self.lock.release()


CARD = Card()


class LocalModel:
    def __init__(self, model: str, eyes: str = "", layers: str = "99", context: int = 8192, seconds=180, start_seconds=120, command=None):
        self.model, self.eyes, self.layers, self.context = model, eyes, layers, context
        self.seconds, self.start_seconds, self.command = seconds, start_seconds, command or [os.environ.get("STARR_LLAMA", "")]
        self.process, self.port, self.key = None, 0, ""

    @property
    def ready(self) -> bool:
        """The program and the model files are on this server."""
        return all(f and Path(f).is_file() for f in [self.command[0], self.model] + ([self.eyes] if self.eyes else []))

    def start(self):
        if not self.ready:
            raise ModelError("The AI model is not installed on this server")
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.key = secrets.token_urlsafe(24)  # other programs on this computer cannot ask the model
        command = [*self.command, "-m", self.model, "-ngl", self.layers, "-c", str(self.context), "-np", "1", "--host", "127.0.0.1", "--port", str(self.port), "--jinja", "--no-webui"]
        if self.eyes:
            command += ["--mmproj", self.eyes]
        # The guard stops the model when our server stops, also when it crashes. The output is not kept, because it could contain medical text.
        self.process = subprocess.Popen([sys.executable, "-P", str(Path(__file__).resolve()), "guard", *command], stdin=subprocess.PIPE,
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=os.environ | {"LLAMA_API_KEY": self.key})
        end = time.monotonic() + self.start_seconds
        while time.monotonic() < end and self.process.poll() is None:
            try:
                if self.call("GET", "/health", None, 2)[0] == 200:
                    return
            except (OSError, http.client.HTTPException):
                pass
            time.sleep(0.3)
        self.stop()
        raise ModelError("The AI model did not start")

    def call(self, method, path, body, seconds):
        line = http.client.HTTPConnection("127.0.0.1", self.port, timeout=seconds)
        try:
            line.request(method, path, None if body is None else json.dumps(body), {"Content-Type": "application/json", "Authorization": f"Bearer {self.key}"})
            answer = line.getresponse()
            return answer.status, answer.read()
        finally:
            line.close()

    def stop(self):
        if self.process:
            self.process.stdin.close()
            try:
                self.process.wait(10)
            except subprocess.TimeoutExpired:
                self.process.kill()
            self.process = None

    def chat(self, messages: list[dict], most_words=400, schema: dict | None = None, wait=600, stop: list[str] | None = None) -> str:
        body = {"temperature": 0, "max_tokens": most_words, "cache_prompt": True, "messages": messages, "chat_template_kwargs": {"enable_thinking": False}}
        if stop:
            body["stop"] = stop
        if schema:
            body["response_format"] = {"type": "json_schema", "json_schema": {"name": "answer", "strict": True, "schema": schema}}
        with CARD.use(self, wait):
            for attempt in (1, 2):
                try:
                    if self.process is None or self.process.poll() is not None:
                        self.start()
                    status, answer = self.call("POST", "/v1/chat/completions", body, self.seconds)
                    if status != 200:
                        raise ModelError(f"The AI model answered with error {status}")
                    return json.loads(answer)["choices"][0]["message"]["content"]
                except (ModelError, OSError, http.client.HTTPException, ValueError, KeyError) as error:
                    self.stop()
                    if attempt == 2:
                        raise ModelError(str(error) or type(error).__name__) from error


def guard(command):
    """Runs the model until our own input closes."""
    child = subprocess.Popen(command, stdin=subprocess.DEVNULL)
    threading.Thread(target=lambda: (child.wait(), os._exit(child.returncode or 0)), daemon=True).start()
    try:
        sys.stdin.buffer.read()
    finally:
        child.kill()


if __name__ == "__main__" and sys.argv[1:2] == ["guard"]:
    guard(sys.argv[2:])
