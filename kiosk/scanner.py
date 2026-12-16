"""
Numérisation de documents via Windows WIA (Windows Image Acquisition).

- Détecte automatiquement les scanners WIA installés sur le PC Windows.
- Empêche toute exécution concurrente de deux numérisations (verrou exclusif).
- Prend en charge la numérisation multipage dans un seul PDF en mémoire vive.
- Génère un lien de téléchargement temporaire sécurisé et efface automatiquement
  les documents numérisés après expiration ou suppression.
- Si aucun scanner WIA n'est disponible, signale honnêtement la limitation en français.

Créé par Younes Mahboubi.
Copyright © 2026 Younes Mahboubi. All rights reserved.
"""

from __future__ import annotations

import io
import sys
import threading
import time
from dataclasses import dataclass
from typing import List, Optional

from PIL import Image

from .security import generate_token, sanitize_filename, constant_time_equals

# Constantes WIA 2.0
WIA_DEVICE_TYPE_SCANNER = 1
WIA_FORMAT_PNG = "{B96B3CAF-0728-11D3-9D7B-0000F81EF32E}"
WIA_IPA_DATATYPE = 4103        # 0=Noir&Blanc, 2=Niveaux de gris, 3=Couleur
WIA_IPS_XRES = 6147
WIA_IPS_YRES = 6148
WIA_IPS_XPOS = 6149
WIA_IPS_YPOS = 6150
WIA_IPS_XEXTENT = 6151
WIA_IPS_YEXTENT = 6152


class ScannerError(Exception):
    """Erreur de numérisation lisible en français."""


@dataclass
class ScannerInfo:
    device_id: str
    name: str
    manufacturer: str


@dataclass
class ScannerStatus:
    available: bool
    scanners: List[ScannerInfo]
    message: str


@dataclass
class ScannedDocument:
    scan_id: str
    download_token: str
    filename: str
    pdf_bytes: bytearray
    page_count: int
    created_at: float


def list_wia_scanners() -> List[ScannerInfo]:
    """Interroge Windows WIA pour lister les scanners disponibles."""
    if not sys.platform.startswith("win"):
        return []
    try:
        import pythoncom
        import win32com.client
    except ImportError:
        return []

    pythoncom.CoInitialize()
    try:
        dm = win32com.client.Dispatch("WIA.DeviceManager")
        found: List[ScannerInfo] = []
        for dev_info in dm.DeviceInfos:
            if int(dev_info.Type) == WIA_DEVICE_TYPE_SCANNER:
                props = dev_info.Properties
                name = str(props("Name").Value) if props.Exists("Name") else "Scanner WIA"
                mfg = str(props("Manufacturer").Value) if props.Exists("Manufacturer") else ""
                found.append(
                    ScannerInfo(
                        device_id=str(dev_info.DeviceID),
                        name=name,
                        manufacturer=mfg,
                    )
                )
        return found
    except Exception:
        return []
    finally:
        try:
            pythoncom.CoUninitialize()
        except Exception:
            pass


def get_scanner_status(preferred_name: str = "") -> ScannerStatus:
    """Vérifie si un scanner WIA utilisable est disponible sur ce PC."""
    if not sys.platform.startswith("win"):
        return ScannerStatus(
            available=False,
            scanners=[],
            message=(
                "La numérisation WIA est disponible uniquement sous Windows "
                "avec un pilote WIA installé."
            ),
        )
    scanners = list_wia_scanners()
    if not scanners:
        return ScannerStatus(
            available=False,
            scanners=[],
            message=(
                "Aucun scanner WIA détecté. Vérifiez que l'imprimante multifonction "
                "est allumée et que son pilote WIA Windows est installé."
            ),
        )
    if preferred_name:
        matches = [s for s in scanners if preferred_name.lower() in s.name.lower()]
        if not matches:
            return ScannerStatus(
                available=False,
                scanners=scanners,
                message=f"Scanner configuré « {preferred_name} » introuvable.",
            )
    return ScannerStatus(
        available=True,
        scanners=scanners,
        message=f"Scanner prêt : {scanners[0].name}",
    )


def _acquire_wia_page_png(
    scanner_name: str = "",
    color: bool = True,
    dpi: int = 200,
) -> bytes:
    """Numérise une page via Windows WIA et retourne les octets PNG."""
    if not sys.platform.startswith("win"):
        raise ScannerError("Numérisation impossible : système non Windows.")

    try:
        import pythoncom
        import win32com.client
    except ImportError as exc:
        raise ScannerError(
            "Le module pywin32 (win32com) est requis pour piloter le scanner WIA."
        ) from exc

    pythoncom.CoInitialize()
    try:
        dm = win32com.client.Dispatch("WIA.DeviceManager")
        target_info = None
        for dev_info in dm.DeviceInfos:
            if int(dev_info.Type) != WIA_DEVICE_TYPE_SCANNER:
                continue
            name = (
                str(dev_info.Properties("Name").Value)
                if dev_info.Properties.Exists("Name")
                else ""
            )
            if not scanner_name or scanner_name.lower() in name.lower():
                target_info = dev_info
                break

        if target_info is None:
            raise ScannerError(
                "Aucun scanner WIA compatible n'a été trouvé. "
                "Vérifiez la connexion USB/réseau et le pilote du scanner."
            )

        device = target_info.Connect()
        if device.Items.Count < 1:
            raise ScannerError("Le scanner n'expose aucune source de numérisation.")

        item = device.Items[1]
        safe_dpi = max(100, min(600, int(dpi)))
        datatype = 3 if color else 2  # 3 = Couleur, 2 = Niveaux de gris

        def _set_prop(prop_id: int, val: int) -> None:
            try:
                for p in item.Properties:
                    if int(p.PropertyID) == prop_id:
                        p.Value = val
                        return
            except Exception:
                pass

        def _set_max_extent(prop_id: int, fallback_px: int) -> None:
            try:
                for p in item.Properties:
                    if int(p.PropertyID) == prop_id:
                        max_val = getattr(p, "SubTypeMax", None)
                        p.Value = int(max_val) if max_val else fallback_px
                        return
            except Exception:
                pass

        # 1. Couleur et résolution d'abord (car les dimensions WIA sont en pixels)
        _set_prop(WIA_IPA_DATATYPE, datatype)
        _set_prop(WIA_IPS_XRES, safe_dpi)
        _set_prop(WIA_IPS_YRES, safe_dpi)
        # 2. Origine à (0, 0) et zone de numérisation sur toute la page (A4 / pleine vitre)
        _set_prop(WIA_IPS_XPOS, 0)
        _set_prop(WIA_IPS_YPOS, 0)
        _set_max_extent(WIA_IPS_XEXTENT, int(8.27 * safe_dpi))
        _set_max_extent(WIA_IPS_YEXTENT, int(11.69 * safe_dpi))

        wia_image = item.Transfer(WIA_FORMAT_PNG)
        raw_bytes = bytes(wia_image.FileData.BinaryData)
        if not raw_bytes:
            raise ScannerError("Le scanner a renvoyé une image vide.")

        # Normalisation en PNG via Pillow pour garantir la compatibilité PDF
        with Image.open(io.BytesIO(raw_bytes)) as img:
            rgb = img.convert("RGB")
            out = io.BytesIO()
            rgb.save(out, format="PNG")
            return out.getvalue()
    except ScannerError:
        raise
    except Exception as exc:
        msg = str(exc)
        if "0x80210003" in msg or "paper" in msg.lower():
            raise ScannerError("Aucun document détecté dans le scanner ou le chargeur.") from exc
        if "0x80210006" in msg or "busy" in msg.lower():
            raise ScannerError("Le scanner est actuellement occupé. Patientez quelques secondes.") from exc
        raise ScannerError(f"Échec de la communication avec le scanner : {exc}") from exc
    finally:
        try:
            pythoncom.CoUninitialize()
        except Exception:
            pass


def images_to_pdf_bytes(png_pages: List[bytes]) -> bytes:
    """Assemble une ou plusieurs pages PNG en mémoire en un seul PDF."""
    if not png_pages:
        raise ScannerError("Aucune page numérisée à assembler.")
    pil_pages: List[Image.Image] = []
    try:
        for raw in png_pages:
            img = Image.open(io.BytesIO(raw)).convert("RGB")
            pil_pages.append(img)
        out = io.BytesIO()
        pil_pages[0].save(
            out,
            format="PDF",
            save_all=True,
            append_images=pil_pages[1:],
            resolution=200.0,
        )
        return out.getvalue()
    finally:
        for img in pil_pages:
            try:
                img.close()
            except Exception:
                pass


class ScanSessionManager:
    """
    Gère les numérisations multipages en RAM avec verrou exclusif et nettoyage auto.
    """

    def __init__(
        self,
        scanner_name: str = "",
        retention_seconds: float = 300.0,
        acquire_fn=_acquire_wia_page_png,
    ):
        self._scanner_name = scanner_name
        self._retention_seconds = max(30.0, float(retention_seconds))
        self._acquire_fn = acquire_fn

        self._lock = threading.RLock()
        self._scan_busy = False
        self._staged_pages: List[bytearray] = []
        self._docs: dict[str, ScannedDocument] = {}
        self._timers: dict[str, threading.Timer] = {}

    @property
    def is_busy(self) -> bool:
        with self._lock:
            return self._scan_busy

    @property
    def staged_page_count(self) -> int:
        with self._lock:
            return len(self._staged_pages)

    def scan_next_page(self, color: bool = True, dpi: int = 200) -> int:
        """
        Numérise une page et l'ajoute au lot en cours en RAM.
        Empêche deux numérisations simultanées.
        """
        with self._lock:
            if self._scan_busy:
                raise ScannerError(
                    "Une numérisation est déjà en cours. Veuillez patienter."
                )
            self._scan_busy = True

        try:
            png_bytes = self._acquire_fn(
                scanner_name=self._scanner_name,
                color=color,
                dpi=dpi,
            )
            with self._lock:
                self._staged_pages.append(bytearray(png_bytes))
                return len(self._staged_pages)
        finally:
            with self._lock:
                self._scan_busy = False

    def clear_staged(self) -> None:
        with self._lock:
            for buf in self._staged_pages:
                for i in range(len(buf)):
                    buf[i] = 0
            self._staged_pages.clear()

    def finalize_pdf(self, custom_name: str = "document_numerise.pdf") -> ScannedDocument:
        """Convertit les pages numérisées en PDF et crée un lien temporaire sécurisé."""
        with self._lock:
            if not self._staged_pages:
                raise ScannerError("Aucune page numérisée à enregistrer.")
            raw_list = [bytes(p) for p in self._staged_pages]
            page_count = len(raw_list)
            self.clear_staged()

        pdf_bytes = images_to_pdf_bytes(raw_list)
        clean_name = sanitize_filename(custom_name or "document_numerise.pdf")
        if not clean_name.lower().endswith(".pdf"):
            clean_name += ".pdf"

        scan_id = generate_token(12)
        download_token = generate_token(18)
        doc = ScannedDocument(
            scan_id=scan_id,
            download_token=download_token,
            filename=clean_name,
            pdf_bytes=bytearray(pdf_bytes),
            page_count=page_count,
            created_at=time.time(),
        )

        with self._lock:
            self._docs[scan_id] = doc
            t = threading.Timer(self._retention_seconds, self.delete_scan, args=(scan_id,))
            t.daemon = True
            self._timers[scan_id] = t
            t.start()

        return doc

    def get_scan(self, scan_id: str, token: str) -> Optional[ScannedDocument]:
        with self._lock:
            doc = self._docs.get(scan_id)
            if doc is None:
                return None
            if not constant_time_equals(token or "", doc.download_token):
                return None
            return doc

    def rename_scan(self, scan_id: str, token: str, new_name: str) -> Optional[str]:
        with self._lock:
            doc = self.get_scan(scan_id, token)
            if doc is None:
                return None
            clean = sanitize_filename(new_name)
            if not clean.lower().endswith(".pdf"):
                clean += ".pdf"
            doc.filename = clean
            return clean

    def delete_scan(self, scan_id: str) -> None:
        with self._lock:
            timer = self._timers.pop(scan_id, None)
            if timer is not None:
                timer.cancel()
            doc = self._docs.pop(scan_id, None)
            if doc is not None:
                for i in range(len(doc.pdf_bytes)):
                    doc.pdf_bytes[i] = 0
                print(f"[SCAN] Document numérisé effacé de la mémoire ({scan_id})")

    def wipe_all(self) -> None:
        with self._lock:
            self.clear_staged()
            for scan_id in list(self._docs.keys()):
                self.delete_scan(scan_id)


if __name__ == "__main__":
    # Diagnostic rapide en ligne de commande : python -m kiosk.scanner
    status = get_scanner_status()
    print("Disponible :", status.available)
    print("Message    :", status.message)
    for sc in status.scanners:
        print(f" - {sc.name} ({sc.manufacturer}) [{sc.device_id}]")
