"""
Gestion automatique du tunnel HTTPS (Cloudflare Quick Tunnel par défaut,
avec option de secours Pinggy SSH pour les opérateurs 4G/5G bloquant trycloudflare.com).

- Détecte si ``cloudflared`` est installé sur le système ou dans le dossier local.
- Télécharge automatiquement le binaire Windows officiel s'il est absent et le vérifie.
- Lance un tunnel HTTPS temporaire vers le serveur local.
- Capture l'URL publique, vérifie qu'elle répond réellement (DNS + HTTPS /health)
  avant d'afficher le code QR, et notifie l'application à chaque changement d'URL.
- Redémarre automatiquement le tunnel en cas de déconnexion ou d'arrêt inattendu.
- Arrête proprement le processus enfant à la fermeture de l'application.

Créé par Younes Mahboubi.
Copyright © 2026 Younes Mahboubi. All rights reserved.
"""

from __future__ import annotations

import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from enum import Enum
from typing import Callable, Optional

from .config import get_app_dir

TRYCLOUDFLARE_RE = re.compile(r"https://(?!api\.|www\.)([a-zA-Z0-9-]+)\.trycloudflare\.com")
PINGGY_URL_RE = re.compile(r"https://[a-zA-Z0-9.-]+\.(?:pinggy\.link|pinggy\.io)")

CLOUDFLARED_WIN_AMD64_URL = (
    "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe"
)
CLOUDFLARED_WIN_386_URL = (
    "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-386.exe"
)


class TunnelStatus(str, Enum):
    STOPPED = "STOPPED"
    INSTALLING = "INSTALLING"
    STARTING = "STARTING"
    ACTIVE = "ACTIVE"
    RECONNECTING = "RECONNECTING"
    ERROR = "ERROR"


def check_internet_connection(timeout: float = 2.5) -> bool:
    """Vérifie rapidement si le PC dispose d'un accès Internet."""
    for host, port in (("1.1.1.1", 443), ("8.8.8.8", 443)):
        try:
            with socket.create_connection((host, port), timeout=timeout):
                return True
        except OSError:
            continue
    return False


def wait_for_public_url_ready(
    url: str,
    stop_event: threading.Event,
    timeout: float = 20.0,
) -> bool:
    """
    Attend que l'URL publique soit résolue en DNS et joignable de bout en bout
    via ``/health`` avant d'afficher le code QR.
    """
    health_url = f"{url.rstrip('/')}/health"
    deadline = time.monotonic() + timeout
    while not stop_event.is_set() and time.monotonic() < deadline:
        try:
            req = urllib.request.Request(
                health_url,
                headers={"User-Agent": "ImpressionMobile-HealthCheck/2.1"},
            )
            with urllib.request.urlopen(req, timeout=3.0) as resp:
                if resp.status == 200:
                    return True
        except Exception:
            pass
        if stop_event.wait(1.0):
            return False
    return False


def _local_cloudflared_path() -> str:
    if sys.platform.startswith("win"):
        base = os.environ.get("LOCALAPPDATA") or get_app_dir()
        target_dir = os.path.join(base, "ImpressionMobile", "bin")
        return os.path.join(target_dir, "cloudflared.exe")
    return os.path.join(get_app_dir(), "bin", "cloudflared")


def find_cloudflared() -> Optional[str]:
    exe_name = "cloudflared.exe" if sys.platform.startswith("win") else "cloudflared"
    candidates = [
        os.path.join(get_app_dir(), exe_name),
        os.path.join(get_app_dir(), "bin", exe_name),
        _local_cloudflared_path(),
    ]
    for path in candidates:
        if os.path.isfile(path) and os.path.getsize(path) > 100_000:
            return path
    found = shutil.which("cloudflared")
    return found or None


def verify_cloudflared_binary(path: str) -> bool:
    if not os.path.isfile(path) or os.path.getsize(path) < 100_000:
        return False
    if sys.platform.startswith("win"):
        try:
            with open(path, "rb") as fh:
                if fh.read(2) != b"MZ":
                    return False
        except OSError:
            return False
    try:
        kwargs = {}
        if sys.platform.startswith("win"):
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        res = subprocess.run(
            [path, "--version"],
            capture_output=True,
            text=True,
            timeout=10,
            **kwargs,
        )
        return res.returncode == 0 and "cloudflared" in (res.stdout + res.stderr).lower()
    except Exception:
        return False


def download_cloudflared(
    on_progress: Optional[Callable[[str], None]] = None,
) -> str:
    if not sys.platform.startswith("win"):
        raise RuntimeError(
            "Téléchargement automatique pris en charge uniquement sous Windows."
        )

    arch = platform.machine().lower()
    url = CLOUDFLARED_WIN_AMD64_URL if "64" in arch or "amd64" in arch else CLOUDFLARED_WIN_386_URL

    dest = _local_cloudflared_path()
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    tmp_dest = dest + ".tmp"

    if on_progress:
        on_progress("Téléchargement de Cloudflare Tunnel (cloudflared)...")

    try:
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "ImpressionMobile-YounesMahboubi/2.1"},
        )
        with urllib.request.urlopen(req, timeout=60) as resp, open(tmp_dest, "wb") as out:
            shutil.copyfileobj(resp, out)

        if not verify_cloudflared_binary(tmp_dest):
            raise RuntimeError("Le fichier téléchargé n'est pas un exécutable cloudflared valide.")

        if os.path.exists(dest):
            os.remove(dest)
        os.replace(tmp_dest, dest)
        return dest
    except Exception as exc:
        if os.path.exists(tmp_dest):
            try:
                os.remove(tmp_dest)
            except OSError:
                pass
        raise RuntimeError(
            f"Impossible de télécharger cloudflared automatiquement : {exc}"
        ) from exc


class TunnelManager:
    """Supervise le cycle de vie du tunnel HTTPS dans un thread dédié."""

    def __init__(
        self,
        local_port: int,
        on_status: Optional[Callable[[TunnelStatus, Optional[str], str], None]] = None,
        binary_path: Optional[str] = None,
        verify_public_url: bool = True,
        provider: str = "cloudflared",
    ):
        self._port = int(local_port)
        self._on_status = on_status
        self._binary_path = binary_path
        self._verify_public_url = verify_public_url
        self._provider = (provider or "cloudflared").lower()

        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._proc_lock = threading.Lock()
        self._proc: Optional[subprocess.Popen] = None

        self._status = TunnelStatus.STOPPED
        self._current_url: Optional[str] = None
        self._last_message: str = "Tunnel arrêté"

    @property
    def current_url(self) -> Optional[str]:
        return self._current_url

    @property
    def status(self) -> TunnelStatus:
        return self._status

    @property
    def provider(self) -> str:
        return self._provider

    def set_provider(self, provider: str) -> None:
        new_p = (provider or "cloudflared").lower()
        if new_p != self._provider:
            self._provider = new_p
            self._binary_path = None
            self.restart()

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run_loop, name="TunnelSupervisor", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        self._terminate_process()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=4.0)
        self._emit(TunnelStatus.STOPPED, None, "Tunnel arrêté")

    def restart(self) -> None:
        self._terminate_process()

    def _emit(self, status: TunnelStatus, url: Optional[str], message: str) -> None:
        self._status = status
        self._current_url = url
        self._last_message = message
        if self._on_status is not None:
            try:
                self._on_status(status, url, message)
            except Exception as exc:
                print(f"[TUNNEL] Erreur callback on_status : {exc}")

    def _ensure_binary(self) -> str:
        if self._provider == "pinggy":
            ssh_path = shutil.which("ssh")
            if not ssh_path:
                raise RuntimeError(
                    "Client OpenSSH (ssh.exe) introuvable pour le tunnel de secours Pinggy."
                )
            return ssh_path

        if self._binary_path and os.path.isfile(self._binary_path):
            return self._binary_path

        found = find_cloudflared()
        if found:
            self._binary_path = found
            return found

        self._emit(
            TunnelStatus.INSTALLING,
            None,
            "Installation automatique de Cloudflare Tunnel...",
        )
        downloaded = download_cloudflared(
            on_progress=lambda msg: self._emit(TunnelStatus.INSTALLING, None, msg)
        )
        self._binary_path = downloaded
        return downloaded

    def _spawn_process(self, binary: str) -> subprocess.Popen:
        if self._provider == "pinggy":
            cmd = [
                binary,
                "-p", "443",
                "-R", f"0:127.0.0.1:{self._port}",
                "-o", "StrictHostKeyChecking=no",
                "-o", "UserKnownHostsFile=/dev/null",
                "-o", "ServerAliveInterval=30",
                "-T",
                "free@a.pinggy.io",
            ]
        else:
            cmd = [
                binary,
                "tunnel",
                "--no-autoupdate",
                "--protocol",
                "http2",
                "--url",
                f"http://127.0.0.1:{self._port}",
            ]
        kwargs = {
            "stdout": subprocess.PIPE,
            "stderr": subprocess.STDOUT,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "bufsize": 1,
        }
        if sys.platform.startswith("win"):
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        return subprocess.Popen(cmd, **kwargs)

    def _terminate_process(self) -> None:
        with self._proc_lock:
            proc = self._proc
            self._proc = None
        if proc is None:
            return
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=3.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=2.0)
        except Exception:
            pass

    def _activate_when_ready(self, url: str) -> None:
        if self._verify_public_url:
            self._emit(
                TunnelStatus.STARTING,
                None,
                "Vérification DNS et HTTPS du tunnel en cours...",
            )
            ready = wait_for_public_url_ready(url, self._stop_event, timeout=20.0)
            if self._stop_event.is_set():
                return
            if not ready:
                print(f"[TUNNEL] Avertissement : /health non confirmé pour {url}, affichage du QR.")
        print(f"[TUNNEL] URL publique active : {url}")
        self._emit(TunnelStatus.ACTIVE, url, "Tunnel sécurisé actif")

    def _run_loop(self) -> None:
        backoff = 2.0
        while not self._stop_event.is_set():
            try:
                binary = self._ensure_binary()
            except Exception as exc:
                self._emit(TunnelStatus.ERROR, None, str(exc))
                if self._stop_event.wait(min(30.0, backoff)):
                    break
                backoff = min(30.0, backoff * 1.5)
                continue

            label = "Pinggy" if self._provider == "pinggy" else "Cloudflare"
            self._emit(
                TunnelStatus.STARTING,
                None,
                f"Connexion au tunnel sécurisé {label}...",
            )

            try:
                proc = self._spawn_process(binary)
                with self._proc_lock:
                    self._proc = proc
            except Exception as exc:
                self._emit(
                    TunnelStatus.ERROR,
                    None,
                    f"Impossible de démarrer le tunnel : {exc}",
                )
                if self._stop_event.wait(min(30.0, backoff)):
                    break
                backoff = min(30.0, backoff * 1.5)
                continue

            url_found = False
            url_regex = PINGGY_URL_RE if self._provider == "pinggy" else TRYCLOUDFLARE_RE
            try:
                if proc.stdout is not None:
                    for raw_line in proc.stdout:
                        if self._stop_event.is_set():
                            break
                        line = raw_line.strip()
                        if not line:
                            continue
                        match = url_regex.search(line)
                        if match and not url_found:
                            url = match.group(0)
                            url_found = True
                            backoff = 2.0
                            threading.Thread(
                                target=self._activate_when_ready,
                                args=(url,),
                                daemon=True,
                                name="TunnelVerify",
                            ).start()
                proc.wait()
            except Exception as exc:
                print(f"[TUNNEL] Erreur de lecture du tunnel : {exc}")
            finally:
                self._terminate_process()

            if self._stop_event.is_set():
                break

            msg = (
                "Tunnel déconnecté — reconnexion automatique..."
                if url_found
                else "Délai de connexion au tunnel — nouvelle tentative..."
            )
            self._emit(TunnelStatus.RECONNECTING, None, msg)
            if self._stop_event.wait(backoff):
                break
            backoff = min(30.0, backoff * 1.5)
