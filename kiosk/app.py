"""
Point d'entrée principal d'Impression Mobile.

Démarre simultanément :
1. Le serveur local Flask/Waitress sur ``127.0.0.1``.
2. Le tunnel HTTPS sécurisé (Cloudflare Quick Tunnel ou Pinggy).
3. Le gestionnaire de numérisation WIA (en mémoire vive).
4. L'interface graphique plein écran en français.

Créé par Younes Mahboubi.
Copyright © 2026 Younes Mahboubi. All rights reserved.
"""

from __future__ import annotations

import atexit
import socket
import threading

from waitress import serve

from . import __author__, __copyright__, __title__, __version__
from .config import CONFIG
from .scanner import ScanSessionManager
from .server import create_app
from .state import Session
from .tunnel import TunnelManager
from .ui.kiosk_app import KioskApp


def _find_available_port(preferred: int) -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(("127.0.0.1", preferred))
            return preferred
        except OSError:
            pass
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def main() -> None:
    print("=" * 60)
    print(f"{__title__} v{__version__} — Créé par {__author__}")
    print(__copyright__)
    print("=" * 60)

    port = _find_available_port(CONFIG.port)
    session = Session(
        retention_seconds=CONFIG.retention_seconds,
        token_ttl_seconds=CONFIG.token_ttl_seconds,
        max_queue_items=CONFIG.max_queue_items,
    )
    scan_mgr = ScanSessionManager(
        scanner_name=CONFIG.scanner_name,
        retention_seconds=CONFIG.scan_retention_seconds,
    )

    flask_app = create_app(session=session, config=CONFIG, scanner=scan_mgr)

    server_thread = threading.Thread(
        target=serve,
        kwargs={"app": flask_app, "host": "127.0.0.1", "port": port, "threads": 8},
        name="FlaskWaitressServer",
        daemon=True,
    )
    server_thread.start()
    print(f"[SERVEUR] Serveur local démarré sur http://127.0.0.1:{port}")

    ui_holder: dict[str, KioskApp] = {}

    def _on_tunnel_status(status, url, message):
        app_ui = ui_holder.get("ui")
        if app_ui is not None:
            app_ui.notify_tunnel_status(status, url, message)

    tunnel = TunnelManager(
        local_port=port,
        on_status=_on_tunnel_status,
        provider=CONFIG.tunnel_provider,
    )

    def _cleanup():
        session.wipe("app_exit")
        scan_mgr.wipe_all()
        tunnel.stop()

    atexit.register(_cleanup)

    app_ui = KioskApp(
        session=session,
        config=CONFIG,
        on_restart_tunnel=tunnel.restart,
        on_change_provider=tunnel.set_provider,
        on_shutdown=_cleanup,
    )
    ui_holder["ui"] = app_ui

    tunnel.start()
    print(f"[{__title__}] Interface démarrée. Raccourci pour quitter : Ctrl+Maj+Q")
    app_ui.mainloop()


if __name__ == "__main__":
    main()
