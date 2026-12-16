"""
Interface graphique d'Impression Mobile (CustomTkinter, 100 % en français).

- Affiche le code QR dynamique ET l'URL publique courte + code numérique à 6 chiffres
  pour un accès facile sans scanner.
- Présente clairement les deux actions : Imprimer un document & Scanner un document.
- Affiche la file d'attente multi-documents et la progression de l'impression par lot.
- Intègre l'icône officielle et l'attribution permanente Younes Mahboubi.

Créé par Younes Mahboubi.
Copyright © 2026 Younes Mahboubi. All rights reserved.
"""

from __future__ import annotations

import os
import sys
import threading
import time
from typing import Callable, List, Optional

import customtkinter as ctk
import qrcode
from PIL import Image

from .. import __author__, __copyright__, __subtitle__, __title__, __version__
from ..config import COLORS, CONFIG, Config, get_asset_path, save_config
from ..printer import PrintOptions, list_printers, print_document, resolve_printer
from ..scanner import ScanSessionManager, ScannerError, get_scanner_status, list_wia_scanners
from ..security import validate_file_content
from ..state import KioskPhase, Session
from ..tunnel import TunnelStatus, check_internet_connection


def build_qr_image(url: str, size: int = 300) -> Image.Image:
    """Génère une image PIL nette du code QR avec marge blanche."""
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=10,
        border=3,
    )
    qr.add_data(url)
    qr.make(fit=True)
    img = qr.make_image(fill_color="#0B0E14", back_color="#FFFFFF").convert("RGB")
    return img.resize((size, size), Image.Resampling.NEAREST)


class KioskApp(ctk.CTk):
    """Fenêtre principale d'Impression Mobile en mode kiosque."""

    def __init__(
        self,
        session: Session,
        config: Config = CONFIG,
        on_restart_tunnel: Optional[Callable[[], None]] = None,
        on_change_provider: Optional[Callable[[str], None]] = None,
        on_shutdown: Optional[Callable[[], None]] = None,
    ):
        super().__init__()
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")

        self.session = session
        self.cfg = config
        self._on_restart_tunnel = on_restart_tunnel
        self._on_change_provider = on_change_provider
        self._on_shutdown = on_shutdown

        self._tunnel_status = TunnelStatus.STARTING
        self._tunnel_url: Optional[str] = None
        self._tunnel_msg: str = "Démarrage du tunnel sécurisé..."
        self._internet_ok: bool = False
        self._printer_ok: bool = False
        self._printer_label_text: str = "Vérification..."
        self._scanner_ok: bool = False
        self._scanner_msg: str = "Vérification..."

        self._last_qr_payload: str = ""
        self._qr_ctk_image: Optional[ctk.CTkImage] = None
        self._logo_ctk_image: Optional[ctk.CTkImage] = None
        self._batch_running: bool = False
        self._reset_deadline: Optional[float] = None

        self.title(f"{__title__} — {__subtitle__}")
        self.configure(fg_color=COLORS["bg"])
        self.geometry("1240x780")
        self.minsize(980, 660)
        self._apply_window_icon()

        if self.cfg.start_fullscreen:
            self.attributes("-fullscreen", True)

        self.protocol("WM_DELETE_WINDOW", self._prompt_exit)
        self.bind(self.cfg.exit_hotkey, lambda _e: self._prompt_exit())
        self.bind("<Control-Shift-Q>", lambda _e: self._prompt_exit())
        self.bind(self.cfg.settings_hotkey, lambda _e: self._open_settings())
        self.bind("<Control-Shift-S>", lambda _e: self._open_settings())

        self._build_layout()
        self._start_health_monitor()
        self.after(250, self._tick)

    def _apply_window_icon(self) -> None:
        try:
            ico = get_asset_path("icon.ico")
            if sys.platform.startswith("win") and os.path.isfile(ico):
                self.iconbitmap(ico)
                return
            png = get_asset_path("icon_64.png")
            if os.path.isfile(png):
                from tkinter import PhotoImage
                self._tk_icon = PhotoImage(file=png)
                self.iconphoto(True, self._tk_icon)
        except Exception:
            pass

    # ------------------------------------------------------------------ #
    #  Mise en page
    # ------------------------------------------------------------------ #
    def _build_layout(self) -> None:
        self.grid_rowconfigure(1, weight=1)
        self.grid_columnconfigure(0, weight=1)

        # --- Barre supérieure -----------------------------------------------
        header = ctk.CTkFrame(
            self,
            fg_color=COLORS["surface"],
            corner_radius=0,
            border_width=1,
            border_color=COLORS["border"],
            height=74,
        )
        header.grid(row=0, column=0, sticky="ew")
        header.grid_columnconfigure(1, weight=1)

        brand_box = ctk.CTkFrame(header, fg_color="transparent")
        brand_box.grid(row=0, column=0, padx=20, pady=10, sticky="w")

        logo_path = get_asset_path("icon_64.png")
        if os.path.isfile(logo_path):
            pil_logo = Image.open(logo_path).convert("RGBA")
            self._logo_ctk_image = ctk.CTkImage(
                light_image=pil_logo, dark_image=pil_logo, size=(42, 42)
            )
            ctk.CTkLabel(brand_box, image=self._logo_ctk_image, text="").pack(
                side="left", padx=(0, 12)
            )

        title_col = ctk.CTkFrame(brand_box, fg_color="transparent")
        title_col.pack(side="left")
        ctk.CTkLabel(
            title_col,
            text=__title__.upper(),
            font=ctk.CTkFont(size=22, weight="bold"),
            text_color=COLORS["text"],
        ).pack(anchor="w")
        ctk.CTkLabel(
            title_col,
            text=__subtitle__,
            font=ctk.CTkFont(size=12),
            text_color=COLORS["muted"],
        ).pack(anchor="w")

        status_box = ctk.CTkFrame(header, fg_color="transparent")
        status_box.grid(row=0, column=1, padx=8, pady=12, sticky="e")

        self._net_pill = self._make_pill(status_box, "Internet : ...")
        self._net_pill.pack(side="left", padx=4)
        self._tunnel_pill = self._make_pill(status_box, "Tunnel : ...")
        self._tunnel_pill.pack(side="left", padx=4)
        self._printer_pill = self._make_pill(status_box, "Imprimante : ...")
        self._printer_pill.pack(side="left", padx=4)
        self._scanner_pill = self._make_pill(status_box, "Scanner : ...")
        self._scanner_pill.pack(side="left", padx=4)

        actions_box = ctk.CTkFrame(header, fg_color="transparent")
        actions_box.grid(row=0, column=2, padx=(6, 18), pady=12, sticky="e")

        ctk.CTkButton(
            actions_box,
            text="Paramètres",
            width=94,
            height=34,
            fg_color=COLORS["surface2"],
            hover_color=COLORS["border"],
            text_color=COLORS["text"],
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self._open_settings,
        ).pack(side="left", padx=4)

        ctk.CTkButton(
            actions_box,
            text="À propos",
            width=80,
            height=34,
            fg_color=COLORS["surface2"],
            hover_color=COLORS["border"],
            text_color=COLORS["text"],
            font=ctk.CTkFont(size=12),
            command=self._open_about,
        ).pack(side="left", padx=4)

        ctk.CTkButton(
            actions_box,
            text="Quitter",
            width=72,
            height=34,
            fg_color=COLORS["danger_bg"],
            hover_color=COLORS["danger"],
            text_color=COLORS["text"],
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self._prompt_exit,
        ).pack(side="left", padx=4)

        # --- Conteneur central ----------------------------------------------
        self._main = ctk.CTkFrame(self, fg_color="transparent")
        self._main.grid(row=1, column=0, sticky="nsew", padx=30, pady=18)
        self._main.grid_rowconfigure(0, weight=1)
        self._main.grid_columnconfigure(0, weight=1)

        self._waiting_frame = self._build_waiting_view(self._main)
        self._status_frame = self._build_status_view(self._main)
        self._show_waiting_view()

        # --- Pied de page permanent -----------------------------------------
        footer = ctk.CTkFrame(
            self,
            fg_color=COLORS["surface"],
            corner_radius=0,
            border_width=1,
            border_color=COLORS["border"],
            height=40,
        )
        footer.grid(row=2, column=0, sticky="ew")
        footer.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            footer,
            text=f"Créé par {__author__}  •  {__copyright__}",
            font=ctk.CTkFont(size=12),
            text_color=COLORS["muted"],
        ).grid(row=0, column=0, padx=22, pady=8, sticky="w")

        ctk.CTkLabel(
            footer,
            text="Raccourcis admin : Ctrl+Maj+S (Paramètres) • Ctrl+Maj+Q (Quitter)",
            font=ctk.CTkFont(size=11),
            text_color=COLORS["faint"],
        ).grid(row=0, column=1, padx=22, pady=8, sticky="e")

    def _make_pill(self, parent, text: str) -> ctk.CTkLabel:
        return ctk.CTkLabel(
            parent,
            text=text,
            fg_color=COLORS["surface2"],
            corner_radius=999,
            padx=12,
            pady=5,
            font=ctk.CTkFont(size=11, weight="bold"),
            text_color=COLORS["muted"],
        )

    def _build_waiting_view(self, parent) -> ctk.CTkFrame:
        frame = ctk.CTkFrame(parent, fg_color="transparent")
        frame.grid_rowconfigure(0, weight=1)
        frame.grid_columnconfigure(0, weight=3)
        frame.grid_columnconfigure(1, weight=2)

        # Carte gauche : QR + URL lisible + Code d'accès à 6 chiffres
        qr_card = ctk.CTkFrame(
            frame,
            fg_color=COLORS["surface"],
            corner_radius=24,
            border_width=1,
            border_color=COLORS["border"],
        )
        qr_card.grid(row=0, column=0, sticky="nsew", padx=(0, 14))
        qr_card.grid_columnconfigure(0, weight=1)
        qr_card.grid_rowconfigure(1, weight=1)

        self._ready_badge = ctk.CTkLabel(
            qr_card,
            text="⏳ Préparation du service...",
            fg_color=COLORS["warning_bg"],
            text_color=COLORS["warning"],
            corner_radius=999,
            padx=16,
            pady=6,
            font=ctk.CTkFont(size=13, weight="bold"),
        )
        self._ready_badge.grid(row=0, column=0, pady=(18, 8))

        self._qr_holder = ctk.CTkFrame(
            qr_card,
            fg_color="#FFFFFF",
            corner_radius=18,
            width=290,
            height=290,
        )
        self._qr_holder.grid(row=1, column=0, padx=20, pady=6)
        self._qr_holder.grid_propagate(False)
        self._qr_holder.grid_rowconfigure(0, weight=1)
        self._qr_holder.grid_columnconfigure(0, weight=1)

        self._qr_label = ctk.CTkLabel(
            self._qr_holder,
            text="Connexion au tunnel sécurisé...\nVeuillez patienter.",
            text_color="#1E293B",
            font=ctk.CTkFont(size=14, weight="bold"),
            justify="center",
        )
        self._qr_label.grid(row=0, column=0, padx=10, pady=10)

        ctk.CTkLabel(
            qr_card,
            text="Scannez le code QR avec votre téléphone",
            font=ctk.CTkFont(size=19, weight="bold"),
            text_color=COLORS["text"],
        ).grid(row=2, column=0, padx=20, pady=(8, 4))

        # Encadré d'accès manuel sans scanner QR
        manual_box = ctk.CTkFrame(
            qr_card,
            fg_color=COLORS["surface2"],
            corner_radius=16,
            border_width=1,
            border_color=COLORS["border"],
        )
        manual_box.grid(row=3, column=0, padx=24, pady=(6, 18), sticky="ew")
        manual_box.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            manual_box,
            text="Sans appareil photo ? Ouvrez Safari ou Chrome et saisissez :",
            font=ctk.CTkFont(size=12),
            text_color=COLORS["muted"],
        ).grid(row=0, column=0, padx=14, pady=(10, 2))

        self._url_label = ctk.CTkLabel(
            manual_box,
            text="En attente de l'adresse publique...",
            font=ctk.CTkFont(size=17, weight="bold"),
            text_color=COLORS["accent"],
            wraplength=560,
        )
        self._url_label.grid(row=1, column=0, padx=14, pady=(2, 6))

        self._code_label = ctk.CTkLabel(
            manual_box,
            text="Code d'accès : ------",
            fg_color=COLORS["bg"],
            corner_radius=10,
            padx=18,
            pady=6,
            font=ctk.CTkFont(size=20, weight="bold"),
            text_color=COLORS["success"],
        )
        self._code_label.grid(row=2, column=0, padx=14, pady=(0, 12))

        # Carte droite : 2 actions principales + File d'attente en direct
        right_card = ctk.CTkFrame(
            frame,
            fg_color=COLORS["surface"],
            corner_radius=24,
            border_width=1,
            border_color=COLORS["border"],
        )
        right_card.grid(row=0, column=1, sticky="nsew", padx=(14, 0))
        right_card.grid_columnconfigure(0, weight=1)
        right_card.grid_rowconfigure(3, weight=1)

        ctk.CTkLabel(
            right_card,
            text="Que souhaitez-vous faire ?",
            font=ctk.CTkFont(size=20, weight="bold"),
            text_color=COLORS["text"],
        ).grid(row=0, column=0, padx=24, pady=(22, 12), sticky="w")

        actions = [
            (
                "🖨️  Imprimer un document",
                f"PDF, JPG ou PNG (max {self.cfg.max_upload_mb} Mo) depuis votre téléphone ou ce PC.",
                self._open_local_print_picker,
            ),
            (
                "📄  Scanner un document",
                "Numérisez une ou plusieurs pages depuis l'imprimante (téléphone ou ce PC).",
                self._open_local_scanner_dialog,
            ),
        ]
        for idx, (title, desc, cmd) in enumerate(actions, start=1):
            box = ctk.CTkFrame(
                right_card,
                fg_color=COLORS["surface2"],
                corner_radius=14,
                border_width=1,
                border_color=COLORS["border"],
            )
            box.grid(row=idx, column=0, padx=20, pady=6, sticky="ew")
            ctk.CTkButton(
                box,
                text=title,
                anchor="w",
                fg_color="transparent",
                hover_color=COLORS["border"],
                font=ctk.CTkFont(size=15, weight="bold"),
                text_color=COLORS["text"],
                command=cmd,
            ).pack(fill="x", padx=10, pady=(8, 2))
            ctk.CTkLabel(
                box,
                text=desc,
                font=ctk.CTkFont(size=12),
                text_color=COLORS["muted"],
                wraplength=350,
                justify="left",
            ).pack(anchor="w", padx=16, pady=(0, 10))

        # File d'attente en direct sur l'écran du PC
        q_box = ctk.CTkFrame(
            right_card,
            fg_color=COLORS["surface2"],
            corner_radius=14,
            border_width=1,
            border_color=COLORS["border"],
        )
        q_box.grid(row=3, column=0, padx=20, pady=(8, 18), sticky="nsew")
        q_box.grid_columnconfigure(0, weight=1)
        q_box.grid_rowconfigure(1, weight=1)

        ctk.CTkLabel(
            q_box,
            text="File d'attente en cours",
            font=ctk.CTkFont(size=14, weight="bold"),
            text_color=COLORS["text"],
        ).grid(row=0, column=0, padx=16, pady=(12, 6), sticky="w")

        self._queue_text = ctk.CTkLabel(
            q_box,
            text="Aucun document en attente.",
            font=ctk.CTkFont(size=12),
            text_color=COLORS["muted"],
            justify="left",
            anchor="nw",
            wraplength=350,
        )
        self._queue_text.grid(row=1, column=0, padx=16, pady=(0, 12), sticky="nsew")

        return frame

    def _build_status_view(self, parent) -> ctk.CTkFrame:
        frame = ctk.CTkFrame(
            parent,
            fg_color=COLORS["surface"],
            corner_radius=24,
            border_width=1,
            border_color=COLORS["border"],
        )
        frame.grid_rowconfigure(0, weight=1)
        frame.grid_columnconfigure(0, weight=1)

        inner = ctk.CTkFrame(frame, fg_color="transparent")
        inner.grid(row=0, column=0, padx=48, pady=36)

        self._status_icon = ctk.CTkLabel(inner, text="🖨️", font=ctk.CTkFont(size=60))
        self._status_icon.pack(pady=(0, 10))

        self._status_title = ctk.CTkLabel(
            inner,
            text="Impression en cours...",
            font=ctk.CTkFont(size=26, weight="bold"),
            text_color=COLORS["text"],
        )
        self._status_title.pack(pady=(0, 8))

        self._status_detail = ctk.CTkLabel(
            inner,
            text="",
            font=ctk.CTkFont(size=14),
            text_color=COLORS["muted"],
            wraplength=760,
            justify="center",
        )
        self._status_detail.pack(pady=(0, 18))

        self._progress = ctk.CTkProgressBar(inner, width=420, height=12)
        self._progress.configure(mode="indeterminate")
        self._progress.pack(pady=(0, 12))

        self._countdown_label = ctk.CTkLabel(
            inner,
            text="",
            font=ctk.CTkFont(size=13),
            text_color=COLORS["faint"],
        )
        self._countdown_label.pack()

        return frame

    def _show_waiting_view(self) -> None:
        self._status_frame.grid_forget()
        self._waiting_frame.grid(row=0, column=0, sticky="nsew")

    def _show_status_view(self) -> None:
        self._waiting_frame.grid_forget()
        self._status_frame.grid(row=0, column=0, sticky="nsew")

    # ------------------------------------------------------------------ #
    #  Mises à jour tunnel & santé système
    # ------------------------------------------------------------------ #
    def notify_tunnel_status(
        self, status: TunnelStatus, url: Optional[str], message: str
    ) -> None:
        self._tunnel_status = status
        self._tunnel_url = url
        self._tunnel_msg = message

    def _start_health_monitor(self) -> None:
        def _worker():
            while True:
                net_ok = check_internet_connection()
                try:
                    pname = resolve_printer(self.cfg.printer_name)
                    p_ok = True
                    p_txt = pname
                except Exception:
                    p_ok = False
                    p_txt = self.cfg.printer_name or "Aucune imprimante"

                sc = get_scanner_status(self.cfg.scanner_name)

                self._internet_ok = net_ok
                self._printer_ok = p_ok
                self._printer_label_text = p_txt
                self._scanner_ok = sc.available
                self._scanner_msg = sc.message
                time.sleep(5.0)

        threading.Thread(target=_worker, daemon=True, name="HealthMonitor").start()

    # ------------------------------------------------------------------ #
    #  Boucle principale UI
    # ------------------------------------------------------------------ #
    def _tick(self) -> None:
        self._refresh_header_pills()

        _rev, phase, items, msg, token, access_code = self.session.snapshot()

        if phase == KioskPhase.WAITING:
            self._show_waiting_view()
            self._update_qr_and_url(token, access_code)
            self._update_waiting_queue(items)
            self._reset_deadline = None

        elif phase == KioskPhase.PRINTING:
            self._show_status_view()
            self._status_icon.configure(text="🖨️")
            self._status_title.configure(
                text="Impression en cours...", text_color=COLORS["text"]
            )
            self._status_detail.configure(text=self._format_batch_lines(items))
            self._progress.pack(pady=(0, 12))
            self._progress.start()
            self._countdown_label.configure(
                text="Traitement de la file sur l'imprimante Windows..."
            )
            if not self._batch_running:
                self._start_batch_worker()

        elif phase == KioskPhase.SUCCESS:
            self._show_status_view()
            self._progress.stop()
            self._progress.pack_forget()
            self._status_icon.configure(text="✅")
            self._status_title.configure(
                text=msg, text_color=COLORS["success"]
            )
            self._status_detail.configure(
                text=self._format_batch_lines(items) + "\n\nDocuments effacés de la mémoire."
            )
            self._handle_auto_reset()

        elif phase == KioskPhase.ERROR:
            self._show_status_view()
            self._progress.stop()
            self._progress.pack_forget()
            self._status_icon.configure(text="⚠️")
            self._status_title.configure(
                text="Échec de l’impression", text_color=COLORS["danger"]
            )
            self._status_detail.configure(
                text=self._format_batch_lines(items) + "\n\nDocuments effacés de la mémoire."
            )
            self._handle_auto_reset()

        self.after(300, self._tick)

    def _format_batch_lines(self, items: List[dict]) -> str:
        lines = []
        for it in items:
            err = f" ({it['error_message']})" if it.get("error_message") else ""
            lines.append(
                f"• {it['name']} [{it['copies']} cop.] — {it['status']}{err}"
            )
        return "\n".join(lines) if lines else "Aucun document."

    def _update_waiting_queue(self, items: List[dict]) -> None:
        if not items:
            self._queue_text.configure(
                text="Aucun document en attente.\nScannez le code QR pour ajouter un ou plusieurs fichiers."
            )
            return
        lines = []
        for idx, it in enumerate(items[:6], start=1):
            kb = max(1, it["size"] // 1024)
            lines.append(
                f"{idx}. {it['name']} ({it['fmt']}, {kb} Ko, {it['pages']} p.) — {it['status']}"
            )
        if len(items) > 6:
            lines.append(f"... et {len(items) - 6} autre(s) document(s)")
        self._queue_text.configure(text="\n".join(lines))

    def _handle_auto_reset(self) -> None:
        if self._reset_deadline is None:
            self._reset_deadline = time.time() + self.cfg.reset_after_print_seconds
        remaining = max(0, int(round(self._reset_deadline - time.time())))
        self._countdown_label.configure(
            text=f"Prêt pour le prochain utilisateur dans {remaining} s..."
        )
        if time.time() >= self._reset_deadline:
            self._reset_deadline = None
            self.session.reset_to_waiting(rotate=True)

    def _refresh_header_pills(self) -> None:
        self._net_pill.configure(
            text="● Internet : Connecté" if self._internet_ok else "● Internet : Hors ligne",
            fg_color=COLORS["success_bg"] if self._internet_ok else COLORS["danger_bg"],
            text_color=COLORS["success"] if self._internet_ok else COLORS["danger"],
        )

        if self._tunnel_status == TunnelStatus.ACTIVE:
            self._tunnel_pill.configure(
                text="● Tunnel : Actif",
                fg_color=COLORS["success_bg"],
                text_color=COLORS["success"],
            )
        elif self._tunnel_status == TunnelStatus.ERROR:
            self._tunnel_pill.configure(
                text="● Tunnel : Erreur",
                fg_color=COLORS["danger_bg"],
                text_color=COLORS["danger"],
            )
        else:
            self._tunnel_pill.configure(
                text="● Tunnel : Connexion...",
                fg_color=COLORS["warning_bg"],
                text_color=COLORS["warning"],
            )

        if self._printer_ok:
            short = (
                self._printer_label_text[:18] + "…"
                if len(self._printer_label_text) > 19
                else self._printer_label_text
            )
            self._printer_pill.configure(
                text=f"● Imprimante : {short}",
                fg_color=COLORS["success_bg"],
                text_color=COLORS["success"],
            )
        else:
            self._printer_pill.configure(
                text="● Imprimante : Indisponible",
                fg_color=COLORS["danger_bg"],
                text_color=COLORS["danger"],
            )

        self._scanner_pill.configure(
            text="● Scanner : Prêt" if self._scanner_ok else "● Scanner : Absent",
            fg_color=COLORS["success_bg"] if self._scanner_ok else COLORS["surface2"],
            text_color=COLORS["success"] if self._scanner_ok else COLORS["muted"],
        )

    def _update_qr_and_url(self, token: str, access_code: str) -> None:
        spaced_code = f"{access_code[:3]} {access_code[3:]}" if len(access_code) == 6 else access_code
        self._code_label.configure(text=f"Code d'accès : {spaced_code}")

        if self._tunnel_status == TunnelStatus.ACTIVE and self._tunnel_url:
            qr_url = f"{self._tunnel_url}/?t={token}"
            if self._printer_ok:
                self._ready_badge.configure(
                    text="✅ Service prêt — Aucun Wi-Fi ni compte requis",
                    fg_color=COLORS["success_bg"],
                    text_color=COLORS["success"],
                )
            else:
                self._ready_badge.configure(
                    text="⚠️ Imprimante indisponible — Vérifiez Windows",
                    fg_color=COLORS["danger_bg"],
                    text_color=COLORS["danger"],
                )

            self._url_label.configure(text=self._tunnel_url)

            if qr_url != self._last_qr_payload:
                self._last_qr_payload = qr_url
                pil_img = build_qr_image(qr_url, size=272)
                self._qr_ctk_image = ctk.CTkImage(
                    light_image=pil_img, dark_image=pil_img, size=(272, 272)
                )
                self._qr_label.configure(image=self._qr_ctk_image, text="")
        else:
            self._last_qr_payload = ""
            self._ready_badge.configure(
                text=f"⏳ {self._tunnel_msg}",
                fg_color=COLORS["warning_bg"],
                text_color=COLORS["warning"],
            )
            self._url_label.configure(text="En attente du tunnel HTTPS...")
            self._qr_label.configure(
                image=None,
                text=f"{self._tunnel_msg}\n\nLe code QR apparaîtra automatiquement.",
            )

    # ------------------------------------------------------------------ #
    #  Exécution séquentielle du lot d'impression
    # ------------------------------------------------------------------ #
    def _start_batch_worker(self) -> None:
        self._batch_running = True

        def _worker():
            try:
                while True:
                    nxt = self.session.claim_next_pending_item()
                    if nxt is None:
                        break
                    item, data = nxt
                    opts = PrintOptions(
                        copies=item.copies,
                        color=item.color,
                        duplex=item.duplex,
                        page_range=item.page_range,
                    )
                    try:
                        res = print_document(
                            data=data,
                            filename=item.name,
                            opts=opts,
                            printer_name=self.cfg.printer_name,
                        )
                        self.session.complete_print_item(
                            item.item_id, True, f"Imprimé sur {res['printer']}"
                        )
                    except Exception as exc:
                        self.session.complete_print_item(
                            item.item_id, False, str(exc)
                        )
            finally:
                self._batch_running = False

        threading.Thread(target=_worker, daemon=True, name="BatchPrintWorker").start()

    # ------------------------------------------------------------------ #
    #  Fenêtres modales (Paramètres, À propos, Quitter)
    # ------------------------------------------------------------------ #

    # ------------------------------------------------------------------ #
    #  Actions locales sur le PC (Imprimer / Scanner directement)
    # ------------------------------------------------------------------ #
    def _open_local_print_picker(self) -> None:
        from tkinter import filedialog, messagebox
        paths = filedialog.askopenfilenames(
            parent=self,
            title="Choisir un ou plusieurs documents à imprimer",
            filetypes=[("Documents pris en charge", "*.pdf *.jpg *.jpeg *.png")],
        )
        if not paths:
            return
        added = 0
        for p in paths:
            try:
                with open(p, "rb") as fh:
                    raw = fh.read(self.cfg.max_upload_bytes + 1)
                clean_name, mimetype, pages = validate_file_content(
                    raw,
                    os.path.basename(p),
                    accepted_extensions=self.cfg.accepted_extensions,
                    max_bytes=self.cfg.max_upload_bytes,
                )
                self.session.add_document(data=raw, name=clean_name, mimetype=mimetype, pages=pages)
                added += 1
            except Exception as exc:
                messagebox.showerror("Erreur", f"{os.path.basename(p)} : {exc}", parent=self)
        if added > 0 and messagebox.askyesno(
            "Impression",
            f"{added} document(s) ajouté(s) à la file. Lancer l'impression maintenant ?",
            parent=self,
        ):
            self.session.start_batch_print(mode="all")

    def _open_local_scanner_dialog(self) -> None:
        from tkinter import filedialog, messagebox
        st = get_scanner_status(self.cfg.scanner_name)
        if not st.available:
            messagebox.showwarning("Scanner indisponible", st.message, parent=self)
            return

        win = ctk.CTkToplevel(self)
        win.title(f"Numériser un document — {__title__}")
        win.geometry("440x300")
        win.configure(fg_color=COLORS["surface"])
        win.transient(self)
        win.grab_set()

        local_scan = ScanSessionManager(
            scanner_name=self.cfg.scanner_name,
            retention_seconds=self.cfg.scan_retention_seconds,
        )

        ctk.CTkLabel(
            win, text="Numérisation directe (WIA)", font=ctk.CTkFont(size=18, weight="bold"), text_color=COLORS["text"]
        ).pack(pady=(20, 6))
        status_lbl = ctk.CTkLabel(
            win, text=st.message, font=ctk.CTkFont(size=12), text_color=COLORS["muted"], wraplength=380
        )
        status_lbl.pack(pady=(0, 14))

        color_var = ctk.BooleanVar(value=True)
        ctk.CTkCheckBox(win, text="Numériser en couleur", variable=color_var, text_color=COLORS["text"]).pack(pady=6)

        def _scan_one():
            status_lbl.configure(text="Numérisation en cours...", text_color=COLORS["warning"])
            win.update_idletasks()
            try:
                cnt = local_scan.scan_next_page(color=bool(color_var.get()), dpi=200)
                status_lbl.configure(
                    text=f"{cnt} page(s) numérisée(s). Ajoutez une autre page ou enregistrez le PDF.",
                    text_color=COLORS["success"],
                )
            except ScannerError as exc:
                status_lbl.configure(text=str(exc), text_color=COLORS["danger"])

        def _save_pdf():
            if local_scan.staged_page_count < 1:
                messagebox.showinfo("Information", "Numérisez d'abord au moins une page.", parent=win)
                return
            dest = filedialog.asksaveasfilename(
                parent=win,
                title="Enregistrer le PDF numérisé",
                defaultextension=".pdf",
                initialfile="document_numerise.pdf",
                filetypes=[("Document PDF", "*.pdf")],
            )
            if not dest:
                return
            doc = local_scan.finalize_pdf(os.path.basename(dest))
            with open(dest, "wb") as fh:
                fh.write(bytes(doc.pdf_bytes))
            local_scan.delete_scan(doc.scan_id)
            messagebox.showinfo("Succès", "PDF numérisé enregistré avec succès.", parent=win)
            win.destroy()

        row = ctk.CTkFrame(win, fg_color="transparent")
        row.pack(pady=18)
        ctk.CTkButton(row, text="📄 Numériser une page", command=_scan_one).pack(side="left", padx=6)
        ctk.CTkButton(row, text="💾 Enregistrer en PDF", command=_save_pdf).pack(side="left", padx=6)

    def _open_settings(self) -> None:
        win = ctk.CTkToplevel(self)
        win.title(f"Paramètres — {__title__}")
        win.geometry("500x470")
        win.configure(fg_color=COLORS["surface"])
        win.transient(self)
        win.grab_set()

        ctk.CTkLabel(
            win,
            text="Paramètres d'Impression Mobile",
            font=ctk.CTkFont(size=19, weight="bold"),
            text_color=COLORS["text"],
        ).pack(anchor="w", padx=24, pady=(18, 12))

        try:
            printers = ["(Imprimante Windows par défaut)"] + list_printers()
        except Exception:
            printers = ["(Imprimante Windows par défaut)"]

        ctk.CTkLabel(
            win, text="Imprimante cible :", font=ctk.CTkFont(size=13), text_color=COLORS["muted"]
        ).pack(anchor="w", padx=24, pady=(4, 4))
        printer_var = ctk.StringVar(
            value=self.cfg.printer_name or "(Imprimante Windows par défaut)"
        )
        ctk.CTkOptionMenu(win, values=printers, variable=printer_var, width=440).pack(
            padx=24, pady=(0, 10)
        )

        scanners = ["(Scanner WIA par défaut)"] + [s.name for s in list_wia_scanners()]
        ctk.CTkLabel(
            win, text="Scanner WIA :", font=ctk.CTkFont(size=13), text_color=COLORS["muted"]
        ).pack(anchor="w", padx=24, pady=(4, 4))
        scanner_var = ctk.StringVar(
            value=self.cfg.scanner_name or "(Scanner WIA par défaut)"
        )
        ctk.CTkOptionMenu(win, values=scanners, variable=scanner_var, width=440).pack(
            padx=24, pady=(0, 10)
        )

        ctk.CTkLabel(
            win, text="Fournisseur de tunnel HTTPS :", font=ctk.CTkFont(size=13), text_color=COLORS["muted"]
        ).pack(anchor="w", padx=24, pady=(4, 4))
        prov_map = {
            "Cloudflare Quick Tunnel (recommandé)": "cloudflared",
            "Pinggy SSH (secours 4G/5G)": "pinggy",
        }
        inv_prov = {v: k for k, v in prov_map.items()}
        prov_var = ctk.StringVar(
            value=inv_prov.get(self.cfg.tunnel_provider, "Cloudflare Quick Tunnel (recommandé)")
        )
        ctk.CTkOptionMenu(win, values=list(prov_map.keys()), variable=prov_var, width=440).pack(
            padx=24, pady=(0, 10)
        )

        fs_var = ctk.BooleanVar(value=self.cfg.start_fullscreen)
        ctk.CTkCheckBox(
            win,
            text="Démarrer en plein écran (mode kiosque)",
            variable=fs_var,
            text_color=COLORS["text"],
        ).pack(anchor="w", padx=24, pady=8)

        btn_row = ctk.CTkFrame(win, fg_color="transparent")
        btn_row.pack(fill="x", padx=24, pady=18)

        def _save():
            p_ch = printer_var.get()
            self.cfg.printer_name = "" if p_ch == "(Imprimante Windows par défaut)" else p_ch
            s_ch = scanner_var.get()
            self.cfg.scanner_name = "" if s_ch == "(Scanner WIA par défaut)" else s_ch
            new_prov = prov_map.get(prov_var.get(), "cloudflared")
            prov_changed = new_prov != self.cfg.tunnel_provider
            self.cfg.tunnel_provider = new_prov
            self.cfg.start_fullscreen = bool(fs_var.get())
            self.attributes("-fullscreen", self.cfg.start_fullscreen)
            save_config(self.cfg)
            if prov_changed and self._on_change_provider is not None:
                self._on_change_provider(new_prov)
            win.destroy()

        ctk.CTkButton(
            btn_row,
            text="Redémarrer le tunnel",
            fg_color=COLORS["surface2"],
            hover_color=COLORS["border"],
            command=lambda: (self._on_restart_tunnel() if self._on_restart_tunnel else None, win.destroy()),
        ).pack(side="left")

        ctk.CTkButton(btn_row, text="Enregistrer", command=_save).pack(side="right")

    def _open_about(self) -> None:
        win = ctk.CTkToplevel(self)
        win.title(f"À propos — {__title__}")
        win.geometry("440x290")
        win.configure(fg_color=COLORS["surface"])
        win.transient(self)
        win.grab_set()

        ctk.CTkLabel(
            win,
            text=f"{__title__} v{__version__}",
            font=ctk.CTkFont(size=22, weight="bold"),
            text_color=COLORS["text"],
        ).pack(pady=(26, 6))

        ctk.CTkLabel(
            win,
            text=__subtitle__,
            font=ctk.CTkFont(size=13),
            text_color=COLORS["muted"],
            justify="center",
        ).pack(pady=(0, 18))

        ctk.CTkLabel(
            win,
            text=f"Créé par {__author__}",
            font=ctk.CTkFont(size=16, weight="bold"),
            text_color=COLORS["accent"],
        ).pack(pady=(0, 6))

        ctk.CTkLabel(
            win,
            text=__copyright__,
            font=ctk.CTkFont(size=12),
            text_color=COLORS["faint"],
        ).pack(pady=(0, 20))

        ctk.CTkButton(win, text="Fermer", width=110, command=win.destroy).pack()

    def _prompt_exit(self) -> None:
        win = ctk.CTkToplevel(self)
        win.title(f"Quitter {__title__}")
        win.geometry("400x200")
        win.configure(fg_color=COLORS["surface"])
        win.transient(self)
        win.grab_set()

        ctk.CTkLabel(
            win,
            text=f"Fermer {__title__} ?",
            font=ctk.CTkFont(size=18, weight="bold"),
            text_color=COLORS["text"],
        ).pack(pady=(28, 8))
        ctk.CTkLabel(
            win,
            text="Le serveur local et le tunnel HTTPS seront arrêtés.",
            font=ctk.CTkFont(size=13),
            text_color=COLORS["muted"],
        ).pack(pady=(0, 22))

        row = ctk.CTkFrame(win, fg_color="transparent")
        row.pack()
        ctk.CTkButton(
            row,
            text="Annuler",
            fg_color=COLORS["surface2"],
            hover_color=COLORS["border"],
            width=110,
            command=win.destroy,
        ).pack(side="left", padx=8)
        ctk.CTkButton(
            row,
            text="Quitter",
            fg_color=COLORS["danger"],
            hover_color="#DC2626",
            width=110,
            command=self._confirm_exit,
        ).pack(side="left", padx=8)

    def _confirm_exit(self) -> None:
        self.session.wipe("shutdown")
        if self._on_shutdown is not None:
            self._on_shutdown()
        self.destroy()
