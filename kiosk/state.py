"""
État partagé de la session d'Impression Mobile (RAM uniquement).

Gère :
- Les jetons de session QR + code numérique court à 6 chiffres (pour accès sans scanner).
- La file d'attente multi-documents en mémoire vive (``bytearray``).
- Les statuts individuels en français pour chaque document et l'impression par lot.
- L'effacement automatique de la mémoire vive après impression, erreur ou expiration.

Créé par Younes Mahboubi.
Copyright © 2026 Younes Mahboubi. All rights reserved.
"""

from __future__ import annotations

import secrets
import threading
import time
from dataclasses import dataclass
from enum import Enum
from typing import Callable, List, Optional

from .printer import parse_page_range
from .security import constant_time_equals, generate_token


class KioskPhase(str, Enum):
    WAITING = "WAITING"       # En attente (QR + code d'accès affichés)
    PRINTING = "PRINTING"     # Lot en cours d'impression
    SUCCESS = "SUCCESS"       # Lot terminé
    ERROR = "ERROR"           # Erreur globale


class ItemStatus(str, Enum):
    PENDING = "En attente"
    READY = "Prêt à imprimer"
    PRINTING = "Impression en cours"
    PRINTED = "Imprimé"
    FAILED = "Échec de l’impression"


@dataclass
class QueueItem:
    item_id: str
    name: str
    fmt: str
    size: int
    mimetype: str
    pages: int
    page_range: str
    copies: int
    color: bool
    duplex: bool
    selected: bool
    status: ItemStatus
    error_message: str
    received_at: float
    buffer: Optional[bytearray] = None

    def to_public_dict(self) -> dict:
        return {
            "item_id": self.item_id,
            "name": self.name,
            "fmt": self.fmt,
            "size": self.size,
            "pages": self.pages,
            "page_range": self.page_range or "all",
            "copies": self.copies,
            "color": self.color,
            "duplex": self.duplex,
            "selected": self.selected,
            "status": self.status.value,
            "error_message": self.error_message,
            "has_bytes": self.buffer is not None,
        }


def _generate_access_code() -> str:
    """Génère un code numérique aléatoire à 6 chiffres."""
    return str(secrets.randbelow(900000) + 100000)


class Session:
    """Gestionnaire thread-safe de la session active et de la file d'impression."""

    def __init__(
        self,
        retention_seconds: float = 300.0,
        token_ttl_seconds: float = 900.0,
        max_queue_items: int = 20,
        on_expire: Optional[Callable[[], None]] = None,
    ):
        self._lock = threading.RLock()
        self._retention_seconds = max(15.0, float(retention_seconds))
        self._token_ttl_seconds = max(60.0, float(token_ttl_seconds))
        self._max_queue_items = max(1, int(max_queue_items))
        self._on_expire = on_expire
        self._timer: Optional[threading.Timer] = None

        self._phase: KioskPhase = KioskPhase.WAITING
        self._status_message: str = "Prêt à imprimer"

        self._session_token: str = generate_token(24)
        self._access_code: str = _generate_access_code()
        self._token_created_at: float = time.time()

        self._queue: List[QueueItem] = []
        self._revision: int = 0

    # --- Jetons QR & Code court à 6 chiffres --------------------------------
    @property
    def current_token(self) -> str:
        with self._lock:
            self._maybe_rotate_idle_locked()
            return self._session_token

    @property
    def access_code(self) -> str:
        with self._lock:
            self._maybe_rotate_idle_locked()
            return self._access_code

    def _maybe_rotate_idle_locked(self) -> None:
        if (
            self._phase == KioskPhase.WAITING
            and not self._queue
            and (time.time() - self._token_created_at > self._token_ttl_seconds)
        ):
            self._rotate_credentials_locked()

    def rotate_credentials(self) -> tuple[str, str]:
        with self._lock:
            return self._rotate_credentials_locked()

    def _rotate_credentials_locked(self) -> tuple[str, str]:
        self._session_token = generate_token(24)
        self._access_code = _generate_access_code()
        self._token_created_at = time.time()
        self._revision += 1
        return self._session_token, self._access_code

    def verify_session_token(self, candidate: str) -> bool:
        with self._lock:
            self._maybe_rotate_idle_locked()
            return constant_time_equals(candidate or "", self._session_token)

    def verify_access_code(self, code: str) -> Optional[str]:
        """Si le code à 6 chiffres est valide, retourne le jeton de session actif."""
        normalized = "".join(ch for ch in (code or "") if ch.isdigit())
        with self._lock:
            self._maybe_rotate_idle_locked()
            if constant_time_equals(normalized, self._access_code):
                return self._session_token
            return None

    # --- File d'attente multi-documents -------------------------------------
    def add_document(
        self,
        data: bytes,
        name: str,
        mimetype: str,
        pages: int,
        copies: int = 1,
        color: bool = False,
        duplex: bool = False,
        page_range: str = "all",
    ) -> QueueItem:
        with self._lock:
            if self._phase == KioskPhase.PRINTING:
                raise RuntimeError(
                    "Une impression est actuellement en cours. Veuillez patienter."
                )
            if len(self._queue) >= self._max_queue_items:
                raise ValueError(
                    f"La file est limitée à {self._max_queue_items} documents par session."
                )
            if self._phase in (KioskPhase.SUCCESS, KioskPhase.ERROR):
                self._phase = KioskPhase.WAITING

            ext = name.rsplit(".", 1)[-1].upper() if "." in name else "PDF"
            item = QueueItem(
                item_id=generate_token(10),
                name=name,
                fmt=ext,
                size=len(data),
                mimetype=mimetype,
                pages=max(1, int(pages)),
                page_range=page_range or "all",
                copies=max(1, int(copies)),
                color=bool(color),
                duplex=bool(duplex),
                selected=True,
                status=ItemStatus.READY,
                error_message="",
                received_at=time.time(),
                buffer=bytearray(data),
            )
            self._queue.append(item)
            self._revision += 1
            self._arm_timer_locked()
            return item

    def list_queue(self) -> List[dict]:
        with self._lock:
            return [it.to_public_dict() for it in self._queue]

    def get_item_bytes(self, item_id: str) -> Optional[tuple[bytes, str, int]]:
        with self._lock:
            for it in self._queue:
                if it.item_id == item_id and it.buffer is not None:
                    return bytes(it.buffer), it.name, it.pages
            return None

    def update_item(
        self,
        item_id: str,
        copies: Optional[int] = None,
        color: Optional[bool] = None,
        duplex: Optional[bool] = None,
        page_range: Optional[str] = None,
        selected: Optional[bool] = None,
        max_copies: int = 10,
    ) -> dict:
        with self._lock:
            for it in self._queue:
                if it.item_id == item_id:
                    if it.status == ItemStatus.PRINTING:
                        raise RuntimeError("Impossible de modifier un document en cours d'impression.")
                    if copies is not None:
                        it.copies = max(1, min(max_copies, int(copies)))
                    if color is not None:
                        it.color = bool(color)
                    if duplex is not None:
                        it.duplex = bool(duplex)
                    if page_range is not None:
                        # Valide immédiatement la plage de pages
                        parse_page_range(page_range, it.pages)
                        it.page_range = page_range.strip() or "all"
                    if selected is not None:
                        it.selected = bool(selected)
                    if it.status in (ItemStatus.PRINTED, ItemStatus.FAILED) and it.buffer is not None:
                        it.status = ItemStatus.READY
                        it.error_message = ""
                    self._revision += 1
                    self._arm_timer_locked()
                    return it.to_public_dict()
            raise KeyError("Document introuvable dans la file.")

    def reorder_queue(self, ordered_ids: List[str]) -> List[dict]:
        with self._lock:
            if self._phase == KioskPhase.PRINTING:
                raise RuntimeError("Impossible de réorganiser pendant l'impression.")
            by_id = {it.item_id: it for it in self._queue}
            new_list: List[QueueItem] = []
            seen = set()
            for iid in ordered_ids:
                if iid in by_id and iid not in seen:
                    new_list.append(by_id[iid])
                    seen.add(iid)
            for it in self._queue:
                if it.item_id not in seen:
                    new_list.append(it)
            self._queue = new_list
            self._revision += 1
            return [it.to_public_dict() for it in self._queue]

    def remove_item(self, item_id: str) -> bool:
        with self._lock:
            for idx, it in enumerate(self._queue):
                if it.item_id == item_id:
                    if it.status == ItemStatus.PRINTING:
                        raise RuntimeError("Impossible de supprimer un document en cours d'impression.")
                    self._wipe_item_buffer_locked(it, "removed")
                    self._queue.pop(idx)
                    self._revision += 1
                    if not self._queue:
                        self._cancel_timer_locked()
                    return True
            return False

    # --- Lancement & exécution du lot ---------------------------------------
    def start_batch_print(self, mode: str = "all") -> int:
        """
        Prépare les documents à imprimer (``mode="all"`` ou ``mode="selected"``)
        et passe en phase ``PRINTING``. Retourne le nombre de documents lancés.
        """
        with self._lock:
            if self._phase == KioskPhase.PRINTING:
                raise RuntimeError("Une impression est déjà en cours.")

            candidates = [
                it
                for it in self._queue
                if it.buffer is not None
                and it.status in (ItemStatus.READY, ItemStatus.PENDING, ItemStatus.FAILED)
                and (mode != "selected" or it.selected)
            ]
            if not candidates:
                raise ValueError(
                    "Aucun document prêt à imprimer dans votre sélection."
                )

            for it in candidates:
                it.status = ItemStatus.PENDING
                it.error_message = ""

            self._phase = KioskPhase.PRINTING
            self._status_message = f"Impression de {len(candidates)} document(s) en cours..."
            self._revision += 1
            self._arm_timer_locked()
            return len(candidates)

    def claim_next_pending_item(self) -> Optional[tuple[QueueItem, bytes]]:
        """Récupère le prochain document ``En attente`` pour le thread d'impression."""
        with self._lock:
            for it in self._queue:
                if it.status == ItemStatus.PENDING and it.buffer is not None:
                    it.status = ItemStatus.PRINTING
                    self._status_message = f"Impression de « {it.name} » en cours..."
                    self._revision += 1
                    snapshot = QueueItem(**{**it.__dict__, "buffer": None})
                    return snapshot, bytes(it.buffer)
            return None

    def complete_print_item(self, item_id: str, success: bool, message: str = "") -> None:
        """Met à jour le statut d'un document imprimé et efface son tampon RAM."""
        with self._lock:
            for it in self._queue:
                if it.item_id == item_id:
                    self._wipe_item_buffer_locked(it, "printed" if success else "print_failed")
                    if success:
                        it.status = ItemStatus.PRINTED
                        it.error_message = ""
                    else:
                        it.status = ItemStatus.FAILED
                        it.error_message = message
                    break

            still_pending = any(
                it.status in (ItemStatus.PENDING, ItemStatus.PRINTING)
                for it in self._queue
            )
            if not still_pending:
                any_ok = any(it.status == ItemStatus.PRINTED for it in self._queue)
                any_err = any(it.status == ItemStatus.FAILED for it in self._queue)
                if any_ok:
                    self._phase = KioskPhase.SUCCESS
                    self._status_message = (
                        "Impression terminée !"
                        if not any_err
                        else "Lot terminé avec certaines erreurs."
                    )
                else:
                    self._phase = KioskPhase.ERROR
                    self._status_message = message or "Échec de l’impression."
            self._revision += 1

    # --- Suivi & Nettoyage --------------------------------------------------
    def snapshot(self) -> tuple[int, KioskPhase, List[dict], str, str, str]:
        """Retourne ``(revision, phase, queue_dicts, status_message, token, access_code)``."""
        with self._lock:
            self._maybe_rotate_idle_locked()
            return (
                self._revision,
                self._phase,
                [it.to_public_dict() for it in self._queue],
                self._status_message,
                self._session_token,
                self._access_code,
            )

    @property
    def has_files(self) -> bool:
        with self._lock:
            return any(it.buffer is not None for it in self._queue)

    def reset_to_waiting(self, rotate: bool = True) -> None:
        with self._lock:
            self._wipe_all_buffers_locked("reset_waiting")
            self._queue.clear()
            self._phase = KioskPhase.WAITING
            self._status_message = "Prêt à imprimer"
            if rotate:
                self._rotate_credentials_locked()
            else:
                self._revision += 1

    def wipe(self, reason: str = "manual") -> None:
        with self._lock:
            self._wipe_all_buffers_locked(reason)
            self._queue.clear()
            self._phase = KioskPhase.WAITING
            self._status_message = "Prêt à imprimer"
            self._revision += 1

    def _wipe_item_buffer_locked(self, it: QueueItem, reason: str) -> None:
        if it.buffer is not None:
            for i in range(len(it.buffer)):
                it.buffer[i] = 0
            it.buffer = None
            print(f"[SESSION] Mémoire effacée pour « {it.name} » ({reason})")

    def _wipe_all_buffers_locked(self, reason: str) -> None:
        for it in self._queue:
            self._wipe_item_buffer_locked(it, reason)
        self._cancel_timer_locked()

    def _arm_timer_locked(self) -> None:
        self._cancel_timer_locked()
        self._timer = threading.Timer(self._retention_seconds, self._expire)
        self._timer.daemon = True
        self._timer.start()

    def _cancel_timer_locked(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def _expire(self) -> None:
        with self._lock:
            if not self._queue and not self.has_files:
                return
            print("[SESSION] Délai de rétention atteint — effacement automatique de la file")
            self._wipe_all_buffers_locked("timeout")
            self._queue.clear()
            self._phase = KioskPhase.WAITING
            self._status_message = "Prêt à imprimer"
            self._rotate_credentials_locked()
        if self._on_expire is not None:
            try:
                self._on_expire()
            except Exception as exc:
                print(f"[SESSION] Erreur on_expire: {exc}")
