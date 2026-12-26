"""Manage the bundled Ollama process and its local generation API."""

import json
import platform
import subprocess
import time
from typing import Optional

import requests

from src.infrastructure.configuration.paths import VENDOR_PATH
from src.infrastructure.external.ollama_service import llm_generation_lock

class EmbeddedOllama:
    """Manages local Ollama instance as child process"""
    
    def __init__(
        self,
        model: str = "qwen2.5-coder:7b-instruct",
        keep_alive: Optional[str] = "2h",
        num_ctx: Optional[int] = 4096,
    ):
        self.model = model
        self.process: Optional[subprocess.Popen] = None
        self.base_url = "http://127.0.0.1:11434"
        self.ollama_path = self._find_or_install_ollama()
        self.keep_alive = keep_alive
        self.num_ctx = num_ctx
        self._started = False
        self._model_loaded = False
        self._available: Optional[bool] = None
    
    def _find_or_install_ollama(self) -> str:
        # Check vendor directory for bundled binary
        system = platform.system().lower()
        machine = platform.machine().lower()
        
        if system == "linux":
            binary_name = "ollama_linux_x64"
        elif system == "darwin":
            binary_name = "ollama_macos_arm64" if machine == "arm64" else "ollama_macos_x64"
        elif system == "windows":
            binary_name = "ollama_windows_x64.exe"
        else:
            binary_name = "ollama"
        
        vendor_binary = VENDOR_PATH / binary_name
        if vendor_binary.exists():
            return str(vendor_binary)
        
        # Check PATH
        import shutil
        path_binary = shutil.which("ollama")
        if path_binary:
            return path_binary
        
        # Fallback - will fail gracefully
        return "ollama"
    
    def _server_responding(self) -> bool:
        try:
            return requests.get(f"{self.base_url}/api/tags", timeout=1).status_code == 200
        except Exception:
            return False

    def start(self) -> bool:
        if self._started:
            self._available = True
            return True
        
        # Reuse a server that is already listening (systemd, a previous game
        # session, a manual `ollama serve`) instead of spawning a second one.
        # Spawning anyway forks a process that cannot bind the port, and each
        # game/seed in a soak run used to do it.
        if self._server_responding():
            self._started = True
            self._available = True
            return True
        
        try:
            self.process = subprocess.Popen(
                [self.ollama_path, "serve"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True
            )
            self._available = self._wait_ready(timeout=30)
            return self._available
        except Exception as e:
            print(f"Failed to start Ollama: {e}")
            self._available = False
            return False
    
    def _wait_ready(self, timeout: int = 30) -> bool:
        start = time.time()
        while time.time() - start < timeout:
            try:
                resp = requests.get(f"{self.base_url}/api/tags", timeout=2)
                if resp.status_code == 200:
                    self._started = True
                    return True
            except:
                pass
            time.sleep(0.5)
        return False
    
    def ensure_model(self) -> bool:
        try:
            resp = requests.get(f"{self.base_url}/api/tags", timeout=5)
            if resp.status_code == 200:
                models = [m.get('name', '') for m in resp.json().get('models', [])]
                if any(self.model in m for m in models):
                    self._available = True
                    return True
            
            # Pull model
            print(f"Pulling model {self.model}...")
            resp = requests.post(
                f"{self.base_url}/api/pull",
                json={"name": self.model},
                timeout=300
            )
            self._available = resp.status_code == 200
            return self._available
        except Exception as e:
            print(f"Model check failed: {e}")
            self._available = False
            return False
    
    def generate(self, prompt: str, **kwargs) -> str:
        # Fast-fail: once startup or a generation has failed, do not make every
        # caller wait for another network timeout. Fallbacks are deterministic.
        if self._available is False:
            return ""
        try:
            # Ollama reads sampling values from "options"; top-level keys are
            # ignored. Probe: top-level temperature 0.0 still sampled randomly.
            options = {
                "temperature": kwargs.get("temperature", 0.7),
                "top_p": kwargs.get("top_p", 0.9),
                "num_predict": kwargs.get("num_predict", 1024),
            }
            num_ctx = kwargs.get("num_ctx", self.num_ctx)
            if num_ctx is not None:
                options["num_ctx"] = int(num_ctx)
            payload = {
                "model": self.model,
                "prompt": prompt,
                "stream": False,
                "options": options,
            }
            keep_alive = kwargs.get("keep_alive", self.keep_alive)
            if keep_alive is not None:
                payload["keep_alive"] = keep_alive
            with llm_generation_lock:
                resp = requests.post(
                    f"{self.base_url}/api/generate",
                    json=payload,
                    timeout=kwargs.get("timeout", 30)
                )
            if resp.status_code == 200:
                self._model_loaded = True
                self._available = True
                return resp.json().get('response', '').strip()
        except Exception as e:
            print(f"Generation error: {e}")
            self._available = False
        return ""
    
    def generate_json(self, prompt: str, **kwargs) -> Optional[dict]:
        response = self.generate(prompt, **kwargs)
        if not response:
            return None
        try:
            start = response.find('{')
            end = response.rfind('}') + 1
            if start >= 0 and end > start:
                return json.loads(response[start:end])
        except json.JSONDecodeError:
            pass
        return None
    
    def purge(self) -> bool:
        """Unload the model from memory, freeing the GPU."""
        if not self._started or not self._model_loaded:
            return True
        try:
            resp = requests.post(
                f"{self.base_url}/api/generate",
                json={"model": self.model, "prompt": "", "keep_alive": "0"},
                timeout=10,
            )
            if resp.status_code == 200:
                self._model_loaded = False
                return True
            return False
        except Exception:
            return False

    def stop(self):
        self.purge()
        if self.process:
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except Exception:
                pass
            self._started = False
            self._model_loaded = False
            self._available = False
