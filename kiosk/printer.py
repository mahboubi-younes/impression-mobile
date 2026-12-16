"""
Impression Windows et aperçu des documents — Python pur (PyMuPDF + pywin32).

``print_document`` rastérise chaque page sélectionnée avec PyMuPDF et l'envoie
vers l'imprimante via un contexte de périphérique (DC) dont le ``DEVMODE``
applique le nombre de copies, la couleur et le recto-verso.

Implémentation d'impression basée sur le moteur PyMuPDF + pywin32 d'origine.
Adapté et maintenu par Younes Mahboubi.
Copyright © 2026 Younes Mahboubi. All rights reserved.
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from typing import List, Optional

try:
    import fitz  # PyMuPDF
except ImportError:  # pragma: no cover
    fitz = None
try:
    import win32con
    import win32gui
    import win32print
    import win32ui
except ImportError:  # pragma: no cover
    win32con = win32gui = win32print = win32ui = None
from PIL import Image, ImageWin

# Plafond de résolution pour éviter une allocation mémoire excessive sur de grandes pages.
MAX_RENDER_DPI = 300


class PrinterError(Exception):
    """Levée avec un message clair en français lorsque l'impression échoue."""


@dataclass
class PrintOptions:
    copies: int = 1
    color: bool = False        # False => noir et blanc (monochrome)
    duplex: bool = False       # True  => recto-verso (bord long)
    page_range: str = ""       # "" ou "all" => toutes les pages, sinon ex: "1-3,5"


def parse_page_range(spec: str, total_pages: int) -> List[int]:
    """
    Analyse une sélection de pages (ex: ``"1-3, 5"``) et retourne la liste
    triée des numéros de pages (base 1). Retourne toutes les pages si vide/``all``.
    """
    total = max(1, int(total_pages))
    cleaned = (spec or "").strip().lower()
    if not cleaned or cleaned in ("all", "tout", "toutes"):
        return list(range(1, total + 1))

    pages: set[int] = set()
    for part in cleaned.split(","):
        token = part.strip()
        if not token:
            continue
        if "-" in token:
            bounds = token.split("-", 1)
            try:
                start = int(bounds[0].strip())
                end = int(bounds[1].strip())
            except ValueError as exc:
                raise PrinterError(
                    f"Plage de pages invalide : « {token} ». Exemple valide : 1-3, 5"
                ) from exc
            if start < 1 or end > total or start > end:
                raise PrinterError(
                    f"La plage « {token} » est hors limites (document de {total} page(s))."
                )
            pages.update(range(start, end + 1))
        else:
            try:
                p = int(token)
            except ValueError as exc:
                raise PrinterError(
                    f"Numéro de page invalide : « {token} »."
                ) from exc
            if p < 1 or p > total:
                raise PrinterError(
                    f"La page {p} n'existe pas (document de {total} page(s))."
                )
            pages.add(p)

    if not pages:
        raise PrinterError("Aucune page valide n'a été sélectionnée.")
    return sorted(pages)


# --------------------------------------------------------------------------- #
#  Découverte des imprimantes
# --------------------------------------------------------------------------- #
def list_printers() -> List[str]:
    flags = win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS
    return [p[2] for p in win32print.EnumPrinters(flags)]


def get_default_printer() -> Optional[str]:
    try:
        return win32print.GetDefaultPrinter()
    except Exception:
        return None


def resolve_printer(name: str = "") -> str:
    """Retourne un nom d'imprimante valide, ou l'imprimante Windows par défaut."""
    if name:
        if name in list_printers():
            return name
        raise PrinterError(
            f'Imprimante « {name} » introuvable. Vérifiez le nom dans les paramètres ou config.json.'
        )
    default = get_default_printer()
    if not default:
        raise PrinterError("Aucune imprimante par défaut n'est configurée dans Windows.")
    return default


# --------------------------------------------------------------------------- #
#  DEVMODE (applique copies / couleur / recto-verso)
# --------------------------------------------------------------------------- #
def _build_devmode(handle, printer_name: str, opts: PrintOptions):
    """Récupère le DEVMODE de l'imprimante et y applique les options choisies."""
    try:
        devmode = win32print.GetPrinter(handle, 2)["pDevMode"]
    except Exception:
        return None
    if devmode is None:
        return None

    devmode.Copies = max(1, int(opts.copies))
    devmode.Fields |= win32con.DM_COPIES

    devmode.Color = win32con.DMCOLOR_COLOR if opts.color else win32con.DMCOLOR_MONOCHROME
    devmode.Fields |= win32con.DM_COLOR

    devmode.Duplex = win32con.DMDUP_VERTICAL if opts.duplex else win32con.DMDUP_SIMPLEX
    devmode.Fields |= win32con.DM_DUPLEX
    return devmode


def _create_dc(printer_name: str, devmode):
    """Crée un DC win32ui pour l'imprimante en appliquant le DEVMODE si possible."""
    if devmode is not None:
        try:
            hdc = win32gui.CreateDC("WINSPOOL", printer_name, devmode)
            return win32ui.CreateDCFromHandle(hdc)
        except Exception as exc:
            print(f"[PRINT] Échec du DC DEVMODE ({exc}) ; repli sur DC standard")
    dc = win32ui.CreateDC()
    dc.CreatePrinterDC(printer_name)
    return dc


# --------------------------------------------------------------------------- #
#  Rendu des pages & Aperçu
# --------------------------------------------------------------------------- #
def _open_document(data: bytes, filename: str):
    """Ouvre des octets PDF ou image en tant que document PyMuPDF."""
    ext = filename.lower().rsplit(".", 1)[-1] if "." in filename else ""
    try:
        if ext == "pdf":
            return fitz.open(stream=data, filetype="pdf")
        return fitz.open(stream=data, filetype=ext or None)
    except Exception:
        img = Image.open(io.BytesIO(data)).convert("RGB")
        pdf_bytes = io.BytesIO()
        img.save(pdf_bytes, format="PDF")
        return fitz.open(stream=pdf_bytes.getvalue(), filetype="pdf")


def _render_page(page, dpi: int) -> Image.Image:
    pix = page.get_pixmap(dpi=dpi, alpha=False)
    return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)


def render_preview_png(
    data: bytes,
    filename: str,
    page_number: int = 1,
    dpi: int = 140,
) -> bytes:
    """
    Rend une page (base 1) d'un document PDF ou d'une image en PNG depuis la RAM.
    Utilisé pour l'aperçu avant impression sur téléphone et sur PC.
    """
    ext = filename.lower().rsplit(".", 1)[-1] if "." in filename else ""
    if ext in ("jpg", "jpeg", "png"):
        with Image.open(io.BytesIO(data)) as img:
            rgb = img.convert("RGB")
            rgb.thumbnail((1200, 1600), Image.Resampling.LANCZOS)
            out = io.BytesIO()
            rgb.save(out, format="PNG")
            return out.getvalue()

    doc = _open_document(data, filename)
    try:
        total = max(1, doc.page_count)
        idx = max(0, min(total - 1, int(page_number) - 1))
        pil_img = _render_page(doc[idx], dpi=min(200, max(90, int(dpi))))
        out = io.BytesIO()
        pil_img.save(out, format="PNG")
        return out.getvalue()
    finally:
        doc.close()


def _draw_fitted(dc, img: Image.Image) -> None:
    """Dessine une image mise à l'échelle et centrée dans la zone imprimable."""
    horz = dc.GetDeviceCaps(win32con.HORZRES)
    vert = dc.GetDeviceCaps(win32con.VERTRES)

    scale = min(horz / img.width, vert / img.height)
    w = max(1, int(img.width * scale))
    h = max(1, int(img.height * scale))
    x = (horz - w) // 2
    y = (vert - h) // 2

    dib = ImageWin.Dib(img)
    dib.draw(dc.GetHandleOutput(), (x, y, x + w, y + h))


# --------------------------------------------------------------------------- #
#  Point d'entrée public
# --------------------------------------------------------------------------- #
def print_document(
    data: bytes,
    filename: str,
    opts: PrintOptions,
    printer_name: str = "",
    output_file: Optional[str] = None,
) -> dict:
    """
    Imprime ``data`` (octets PDF ou image) avec les options et la plage de pages.

    Retourne un dictionnaire de résumé en cas de succès ; lève :class:`PrinterError`
    avec un message clair en français en cas d'échec.
    """
    target = resolve_printer(printer_name)

    try:
        doc = _open_document(data, filename)
    except Exception as exc:
        raise PrinterError(f"Impossible de lire le document : {exc}") from exc

    page_count = doc.page_count or 1
    try:
        selected_pages = parse_page_range(opts.page_range, page_count)
    except PrinterError:
        doc.close()
        raise

    try:
        handle = win32print.OpenPrinter(target)
    except Exception as exc:
        doc.close()
        raise PrinterError(f'Impossible d\'ouvrir l\'imprimante « {target} » : {exc}') from exc

    dc = None
    started = False
    try:
        devmode = _build_devmode(handle, target, opts)
        dc = _create_dc(target, devmode)

        render_dpi = min(
            MAX_RENDER_DPI,
            max(150, dc.GetDeviceCaps(win32con.LOGPIXELSX) or 300),
        )

        if output_file:
            dc.StartDoc(f"Impression Mobile — {filename}", output_file)
        else:
            dc.StartDoc(f"Impression Mobile — {filename}")
        started = True
        for page_num in selected_pages:
            img = _render_page(doc[page_num - 1], render_dpi)
            dc.StartPage()
            _draw_fitted(dc, img)
            dc.EndPage()
        dc.EndDoc()
        started = False
    except PrinterError:
        raise
    except Exception as exc:
        if dc is not None and started:
            try:
                dc.AbortDoc()
            except Exception:
                pass
        raise PrinterError(_friendly_error(exc, target)) from exc
    finally:
        if dc is not None:
            try:
                dc.DeleteDC()
            except Exception:
                pass
        try:
            win32print.ClosePrinter(handle)
        except Exception:
            pass
        doc.close()

    return {
        "printer": target,
        "pages": page_count,
        "printed_pages": len(selected_pages),
        "copies": opts.copies,
        "color": opts.color,
        "duplex": opts.duplex,
    }


def _friendly_error(exc: Exception, printer: str) -> str:
    msg = str(exc).lower()
    if "startdoc" in msg or "spool" in msg:
        return (
            f'L\'imprimante « {printer} » a refusé le document. '
            "Vérifiez qu'elle est allumée, connectée et prête dans Windows."
        )
    return f'Échec de l\'impression sur « {printer} » : {exc}'
