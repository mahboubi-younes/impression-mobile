"""
Configuration d'Impression Mobile.

Les valeurs par défaut peuvent être personnalisées dans un fichier ``config.json``
placé à côté de l'exécutable ou à la racine du projet.

Créé par Younes Mahboubi.
Copyright © 2026 Younes Mahboubi. All rights reserved.
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass, field


def get_app_dir() -> str:
    """Retourne le dossier racine de l'application (à côté du .exe ou du projet)."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def get_asset_path(filename: str) -> str:
    """Retourne le chemin d'une ressource dans ``kiosk/assets`` (compatible PyInstaller)."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        candidate = os.path.join(sys._MEIPASS, "kiosk", "assets", filename)
        if os.path.isfile(candidate):
            return candidate
    return os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "assets", filename
    )


# Palette sombre moderne pour l'interface kiosque
COLORS = {
    "bg": "#0B0E14",
    "surface": "#131822",
    "surface2": "#1A2130",
    "border": "#263042",
    "text": "#F1F5F9",
    "muted": "#94A3B8",
    "faint": "#64748B",
    "accent": "#3B82F6",
    "accent_hover": "#2563EB",
    "success": "#10B981",
    "success_bg": "#064E3B",
    "danger": "#EF4444",
    "danger_bg": "#7F1D1D",
    "warning": "#F59E0B",
    "warning_bg": "#78350F",
}


@dataclass
class Config:
    # --- Impression ----------------------------------------------------------
    # Chaîne vide => utilise l'imprimante Windows par défaut.
    printer_name: str = ""
    max_copies: int = 10
    max_queue_items: int = 20

    # --- Numérisation (Scanner WIA) ------------------------------------------
    scanner_name: str = ""
    scan_retention_seconds: float = 300.0   # Suppression auto des scans après 5 min

    # --- Serveur local & Tunnel ----------------------------------------------
    port: int = 5000
    max_upload_mb: int = 25
    # "cloudflared" (défaut) ou "pinggy" (secours si trycloudflare.com est bloqué en 4G/5G)
    tunnel_provider: str = "cloudflared"

    # --- Sécurité & Rétention ------------------------------------------------
    retention_seconds: float = 300.0        # Durée max en RAM avant effacement auto
    reset_after_print_seconds: float = 6.0  # Retour à l'écran QR après lot terminé
    token_ttl_seconds: float = 900.0        # Rotation auto du QR inactif (15 min)
    duplicate_cooldown_seconds: float = 10.0
    rate_limit_per_minute: int = 30

    # --- Interface Kiosque ---------------------------------------------------
    start_fullscreen: bool = True
    exit_hotkey: str = "<Control-Shift-q>"
    settings_hotkey: str = "<Control-Shift-s>"

    # --- Formats acceptés (strict) -------------------------------------------
    accepted_extensions: tuple = field(
        default_factory=lambda: (".pdf", ".jpg", ".jpeg", ".png")
    )

    @property
    def max_upload_bytes(self) -> int:
        return max(1, int(self.max_upload_mb)) * 1024 * 1024


def load_config() -> Config:
    """Charge les valeurs par défaut puis applique ``config.json`` s'il existe."""
    cfg = Config()
    path = os.path.join(get_app_dir(), "config.json")
    if os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            for key, value in data.items():
                if key == "accepted_extensions":
                    if isinstance(value, (list, tuple)):
                        cfg.accepted_extensions = tuple(
                            str(ext).lower() for ext in value
                        )
                elif hasattr(cfg, key):
                    setattr(cfg, key, value)
        except (OSError, ValueError) as exc:
            print(f"[CONFIG] Fichier config.json ignoré ({exc})")
    return cfg


def save_config(cfg: Config) -> None:
    """Sauvegarde la configuration actuelle dans ``config.json``."""
    path = os.path.join(get_app_dir(), "config.json")
    data = asdict(cfg)
    data["accepted_extensions"] = list(cfg.accepted_extensions)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, ensure_ascii=False)


CONFIG = load_config()
