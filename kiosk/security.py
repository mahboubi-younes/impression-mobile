"""
Sécurité, validation des fichiers et limitation de débit.

Créé par Younes Mahboubi.
Copyright © 2026 Younes Mahboubi. All rights reserved.
"""

from __future__ import annotations

import hashlib
import hmac
import io
import os
import re
import secrets
import threading
import time
from collections import defaultdict, deque
from typing import Optional, Tuple

from PIL import Image

try:
    import fitz  # PyMuPDF
except ImportError:  # pragma: no cover - géré dans les environnements sans PyMuPDF
    fitz = None


ALLOWED_EXTENSIONS = (".pdf", ".jpg", ".jpeg", ".png")
_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


class ValidationError(Exception):
    """Erreur de validation lisible en français pour l'utilisateur."""


def generate_token(nbytes: int = 24) -> str:
    """Génère un jeton cryptographiquement aléatoire."""
    return secrets.token_urlsafe(nbytes)


def constant_time_equals(a: str, b: str) -> bool:
    """Comparaison en temps constant pour éviter les attaques temporelles."""
    if not a or not b:
        return False
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def sanitize_filename(raw_name: str, max_length: int = 80) -> str:
    """
    Nettoie un nom de fichier pour empêcher toute traversée de répertoire
    ou caractère dangereux.
    """
    base = os.path.basename((raw_name or "").replace("\\", "/")).strip()
    if not base:
        return "document.pdf"
    stem, ext = os.path.splitext(base)
    ext = ext.lower()
    clean_stem = _SAFE_NAME_RE.sub("_", stem).strip("._-") or "document"
    max_stem = max(8, max_length - len(ext))
    return f"{clean_stem[:max_stem]}{ext}"


def sha256_bytes(data: bytes) -> str:
    """Retourne l'empreinte SHA-256 hexadécimale d'un tampon mémoire."""
    return hashlib.sha256(data).hexdigest()


def validate_file_content(
    data: bytes,
    filename: str,
    accepted_extensions: Tuple[str, ...] = ALLOWED_EXTENSIONS,
    max_bytes: int = 25 * 1024 * 1024,
) -> Tuple[str, str, int]:
    """
    Vérifie l'extension, la taille, les octets magiques et la structure réelle
    du fichier (PDF, JPG ou PNG).

    Retourne ``(clean_filename, mimetype, page_count)`` ou lève ``ValidationError``.
    """
    if not data:
        raise ValidationError("Le fichier envoyé est vide.")

    if len(data) > max_bytes:
        max_mb = max(1, max_bytes // (1024 * 1024))
        raise ValidationError(
            f"Le fichier est trop volumineux (maximum autorisé : {max_mb} Mo)."
        )

    clean_name = sanitize_filename(filename)
    _, ext = os.path.splitext(clean_name)
    ext = ext.lower()

    if ext not in accepted_extensions:
        raise ValidationError(
            "Format non pris en charge. Seuls les fichiers PDF, JPG et PNG sont acceptés."
        )

    if ext == ".pdf":
        if not data.lstrip().startswith(b"%PDF-"):
            raise ValidationError(
                "Le fichier ne correspond pas à un document PDF valide."
            )
        pages = _validate_pdf(data)
        return clean_name, "application/pdf", pages

    if ext in (".jpg", ".jpeg"):
        if not data.startswith(b"\xff\xd8\xff"):
            raise ValidationError(
                "Le fichier ne correspond pas à une image JPEG valide."
            )
        _validate_image(data, expected_format="JPEG")
        return clean_name, "image/jpeg", 1

    if ext == ".png":
        if not data.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValidationError(
                "Le fichier ne correspond pas à une image PNG valide."
            )
        _validate_image(data, expected_format="PNG")
        return clean_name, "image/png", 1

    raise ValidationError("Format de fichier non autorisé.")


def _validate_pdf(data: bytes) -> int:
    """Vérifie qu'un PDF est lisible, non chiffré et contient au moins 1 page."""
    if fitz is not None:
        try:
            doc = fitz.open(stream=data, filetype="pdf")
        except Exception as exc:
            raise ValidationError(
                "Impossible de lire ce fichier PDF. Il est peut-être corrompu."
            ) from exc
        try:
            if getattr(doc, "is_encrypted", False):
                raise ValidationError(
                    "Ce PDF est protégé par un mot de passe et ne peut pas être imprimé."
                )
            pages = doc.page_count
            if pages < 1:
                raise ValidationError("Ce document PDF ne contient aucune page.")
            return pages
        finally:
            doc.close()

    # Repli léger si PyMuPDF n'est pas disponible (ex: environnement de test minimal)
    if b"%%EOF" not in data[-2048:] and b"/Page" not in data:
        raise ValidationError("Structure PDF invalide ou incomplète.")
    count = len(re.findall(rb"/Type\s*/Page\b", data))
    return max(1, count)


def _validate_image(data: bytes, expected_format: str) -> None:
    """Vérifie qu'une image est décodable et correspond au format attendu."""
    try:
        with Image.open(io.BytesIO(data)) as img:
            if img.format != expected_format:
                raise ValidationError(
                    f"Le contenu du fichier ne correspond pas au format {expected_format}."
                )
            img.verify()
    except ValidationError:
        raise
    except Exception as exc:
        raise ValidationError(
            "L'image est corrompue ou illisible."
        ) from exc


class RateLimiter:
    """Limiteur de débit par fenêtre glissante en mémoire (thread-safe)."""

    def __init__(self, max_requests: int = 15, window_seconds: float = 60.0):
        self._max = max(1, int(max_requests))
        self._window = max(1.0, float(window_seconds))
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        cutoff = now - self._window
        with self._lock:
            q = self._hits[key]
            while q and q[0] < cutoff:
                q.popleft()
            if len(q) >= self._max:
                return False
            q.append(now)
            return True

    def clear(self) -> None:
        with self._lock:
            self._hits.clear()
