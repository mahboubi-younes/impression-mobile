"""
Serveur web local Flask pour Impression Mobile.

Fonctionnalités :
- Accès par code QR (?t=...) OU saisie manuelle de l'URL + code à 6 chiffres.
- File d'attente multi-documents, réorganisation, suppression, impression par lot.
- Aperçu PDF/Image page par page depuis la RAM + zoom + sélection de pages.
- Numérisation WIA multipage en PDF avec aperçu, renommage et lien de téléchargement sécurisé.
- Zéro stockage permanent sur disque.

Créé par Younes Mahboubi.
Copyright © 2026 Younes Mahboubi. All rights reserved.
"""

from __future__ import annotations

import json as _json
import os
from typing import Optional

from flask import Flask, Response, jsonify, redirect, render_template_string, request, send_file

from . import __author__, __copyright__, __subtitle__, __title__
from .config import CONFIG, Config, get_asset_path
from .printer import parse_page_range, render_preview_png
from .scanner import ScannerError, ScanSessionManager, get_scanner_status
from .security import RateLimiter, ValidationError, validate_file_content
from .state import KioskPhase, Session


def _client_ip() -> str:
    cf_ip = request.headers.get("CF-Connecting-IP")
    if cf_ip:
        return cf_ip.strip()
    xff = request.headers.get("X-Forwarded-For")
    if xff:
        return xff.split(",")[0].strip()
    return request.remote_addr or "unknown"


ACCESS_CODE_HTML = """<!DOCTYPE html>
<html lang="fr">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1">
  <title>{{ title }} — Code d'accès</title>
  <link rel="icon" type="image/png" href="/favicon.png">
  <style>
    * { box-sizing: border-box; margin: 0; padding: 0; }
    body {
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: #0B0E14; color: #F1F5F9; min-height: 100vh;
      display: flex; flex-direction: column; justify-content: space-between; padding: 20px;
    }
    .card {
      width: 100%; max-width: 420px; margin: auto; background: #131822;
      border: 1px solid #263042; border-radius: 22px; padding: 30px 24px; text-align: center;
      box-shadow: 0 20px 50px rgba(0,0,0,0.45);
    }
    .logo { width: 56px; height: 56px; border-radius: 14px; margin-bottom: 12px; }
    h1 { font-size: 22px; font-weight: 700; margin-bottom: 6px; }
    .sub { font-size: 13px; color: #94A3B8; margin-bottom: 22px; }
    label { display: block; font-size: 14px; color: #CBD5E1; margin-bottom: 10px; font-weight: 500; }
    input[type=text] {
      width: 100%; padding: 14px; border-radius: 14px; border: 1px solid #334155;
      background: #0B0E14; color: #F8FAFC; font-size: 26px; font-weight: 700;
      text-align: center; letter-spacing: 6px; margin-bottom: 16px;
    }
    button {
      width: 100%; border: none; border-radius: 14px; padding: 14px;
      background: #3B82F6; color: #fff; font-size: 16px; font-weight: 700; cursor: pointer;
    }
    .err {
      margin-top: 14px; padding: 10px 12px; border-radius: 10px;
      background: rgba(239,68,68,0.15); border: 1px solid rgba(239,68,68,0.4);
      color: #FCA5A5; font-size: 13px;
    }
    footer {
      text-align: center; font-size: 12px; color: #64748B; margin-top: 20px; line-height: 1.5;
    }
  </style>
</head>
<body>
  <div class="card">
    <img class="logo" src="/icon.png" alt="Impression Mobile">
    <h1>{{ title }}</h1>
    <p class="sub">{{ subtitle }}</p>
    <form method="POST" action="/auth/code">
      <label for="code">Entrez le code à 6 chiffres affiché sur l'écran du PC :</label>
      <input id="code" name="code" type="text" inputmode="numeric" maxlength="6" placeholder="000000" required autofocus>
      <button type="submit">Accéder au service</button>
    </form>
    {% if error %}
    <div class="err">{{ error }}</div>
    {% endif %}
  </div>
  <footer>
    Créé par {{ author }}<br>{{ copyright }}
  </footer>
</body>
</html>
"""


MOBILE_APP_HTML = """<!DOCTYPE html>
<html lang="fr">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1">
  <title>{{ title }}</title>
  <link rel="icon" type="image/png" href="/favicon.png">
  <style>
    * { box-sizing: border-box; margin: 0; padding: 0; }
    body {
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: #0B0E14; color: #F1F5F9; min-height: 100vh;
      display: flex; flex-direction: column; justify-content: space-between; padding: 14px;
    }
    .wrap {
      width: 100%; max-width: 560px; margin: 8px auto;
      background: #131822; border: 1px solid #263042; border-radius: 22px;
      padding: 20px 18px; box-shadow: 0 20px 50px rgba(0,0,0,0.45);
    }
    .top { display: flex; align-items: center; gap: 12px; margin-bottom: 16px; }
    .top img { width: 44px; height: 44px; border-radius: 11px; }
    .top h1 { font-size: 20px; font-weight: 700; }
    .top p { font-size: 12px; color: #94A3B8; }

    .tabs { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; margin-bottom: 18px; }
    .tab-btn {
      border: 1px solid #263042; background: #1A2130; color: #94A3B8;
      padding: 12px 10px; border-radius: 14px; font-size: 14px; font-weight: 700;
      cursor: pointer; text-align: center;
    }
    .tab-btn.active { background: #3B82F6; color: #fff; border-color: #3B82F6; }

    .dropzone {
      display: block; border: 2px dashed #334155; border-radius: 16px;
      background: #1A2130; padding: 20px 14px; text-align: center; cursor: pointer;
      margin-bottom: 14px;
    }
    .dropzone:hover { border-color: #3B82F6; background: rgba(59,130,246,0.08); }
    .dropzone input { display: none; }
    .dz-title { font-size: 15px; font-weight: 700; color: #F8FAFC; }
    .dz-sub { font-size: 12px; color: #94A3B8; margin-top: 4px; }

    .q-list { display: flex; flex-direction: column; gap: 10px; margin-bottom: 16px; }
    .q-item {
      background: #1A2130; border: 1px solid #263042; border-radius: 14px; padding: 12px;
    }
    .q-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
    .q-check { display: flex; align-items: center; gap: 8px; min-width: 0; flex: 1; }
    .q-name { font-size: 14px; font-weight: 700; color: #F8FAFC; word-break: break-word; }
    .q-meta { font-size: 12px; color: #94A3B8; margin-top: 4px; }
    .badge {
      display: inline-block; padding: 3px 9px; border-radius: 999px; font-size: 11px; font-weight: 700;
      white-space: nowrap;
    }
    .st-ready { background: rgba(59,130,246,0.18); color: #93C5FD; }
    .st-pending { background: rgba(245,158,11,0.18); color: #FCD34D; }
    .st-printing { background: rgba(245,158,11,0.25); color: #FBBF24; }
    .st-printed { background: rgba(16,185,129,0.2); color: #6EE7B7; }
    .st-failed { background: rgba(239,68,68,0.2); color: #FCA5A5; }

    .q-controls {
      display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin-top: 10px;
      padding-top: 10px; border-top: 1px solid #263042;
    }
    .mini-btn {
      border: 1px solid #334155; background: #0F172A; color: #E2E8F0;
      padding: 6px 10px; border-radius: 9px; font-size: 12px; font-weight: 600; cursor: pointer;
    }
    .mini-btn.active { background: #3B82F6; border-color: #3B82F6; color: #fff; }
    .mini-btn.danger { color: #FCA5A5; border-color: #7F1D1D; }

    .btn-row { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; }
    .primary-btn {
      width: 100%; border: none; border-radius: 14px; padding: 14px;
      background: #3B82F6; color: #fff; font-size: 15px; font-weight: 700; cursor: pointer;
    }
    .primary-btn.sec { background: #1E293B; border: 1px solid #334155; }
    .primary-btn:disabled { opacity: 0.45; cursor: not-allowed; }

    .status-box {
      margin-top: 12px; padding: 12px; border-radius: 12px; font-size: 13px;
      display: none; text-align: center; line-height: 1.45;
    }
    .s-info { background: rgba(59,130,246,0.14); border: 1px solid rgba(59,130,246,0.35); color: #BFDBFE; }
    .s-ok { background: rgba(16,185,129,0.15); border: 1px solid rgba(16,185,129,0.4); color: #6EE7B7; }
    .s-err { background: rgba(239,68,68,0.15); border: 1px solid rgba(239,68,68,0.4); color: #FCA5A5; }

    /* Modal Aperçu */
    .modal-bg {
      position: fixed; inset: 0; background: rgba(0,0,0,0.82); display: none;
      align-items: center; justify-content: center; padding: 12px; z-index: 50;
    }
    .modal {
      width: 100%; max-width: 560px; max-height: 92vh; overflow-y: auto;
      background: #131822; border: 1px solid #334155; border-radius: 18px; padding: 16px;
    }
    .modal-top { display: flex; justify-content: space-between; align-items: center; margin-bottom: 10px; }
    .preview-box {
      background: #0B0E14; border: 1px solid #263042; border-radius: 12px;
      height: 340px; overflow: auto; display: flex; align-items: center; justify-content: center;
      margin-bottom: 10px;
    }
    .preview-box img { max-width: 100%; transform-origin: center center; transition: transform 0.15s; }
    .nav-bar { display: flex; justify-content: space-between; align-items: center; gap: 6px; margin-bottom: 12px; flex-wrap: wrap; }
    .range-box {
      background: #1A2130; border: 1px solid #263042; border-radius: 12px; padding: 12px; margin-bottom: 12px;
    }
    .range-box input[type=text] {
      width: 100%; margin-top: 6px; padding: 9px 10px; border-radius: 9px;
      border: 1px solid #334155; background: #0B0E14; color: #F8FAFC; font-size: 14px;
    }

    .scan-card {
      background: #1A2130; border: 1px solid #263042; border-radius: 16px; padding: 16px;
    }
    .opt-row { display: flex; justify-content: space-between; align-items: center; padding: 8px 0; }
    .opt-row + .opt-row { border-top: 1px solid #263042; }
    .scan-result {
      margin-top: 14px; padding: 14px; border-radius: 14px;
      background: rgba(16,185,129,0.12); border: 1px solid rgba(16,185,129,0.35);
      display: none;
    }
    .scan-result input {
      width: 100%; padding: 9px; border-radius: 9px; border: 1px solid #334155;
      background: #0B0E14; color: #fff; margin: 8px 0; font-size: 14px;
    }

    footer {
      text-align: center; font-size: 12px; color: #64748B; margin: 14px auto 4px; line-height: 1.5;
    }
  </style>
</head>
<body>
  <div class="wrap">
    <div class="top">
      <img src="/icon.png" alt="Impression Mobile">
      <div>
        <h1>{{ title }}</h1>
        <p>{{ subtitle }}</p>
      </div>
    </div>

    <div class="tabs">
      <button type="button" class="tab-btn active" id="tabPrintBtn">🖨️ Imprimer un document</button>
      <button type="button" class="tab-btn" id="tabScanBtn">📄 Scanner un document</button>
    </div>

    <!-- ONGLET IMPRESSION -->
    <div id="printPane">
      <label class="dropzone" id="dropzone">
        <input type="file" id="fileInput" accept=".pdf,.jpg,.jpeg,.png" multiple>
        <div class="dz-title">➕ Ajouter un ou plusieurs documents</div>
        <div class="dz-sub">PDF, JPG, PNG • Max {{ max_mb }} Mo par fichier • File multi-documents</div>
      </label>

      <div class="q-list" id="queueList"></div>

      <div class="btn-row">
        <button type="button" class="primary-btn" id="printAllBtn" disabled>Imprimer tout</button>
        <button type="button" class="primary-btn sec" id="printSelBtn" disabled>Imprimer la sélection</button>
      </div>
      <div class="status-box" id="printStatus"></div>
    </div>

    <!-- ONGLET NUMÉRISATION -->
    <div id="scanPane" style="display:none;">
      <div class="scan-card">
        <div id="scanAvailMsg" style="font-size:13px; color:#94A3B8; margin-bottom:12px;">
          Vérification du scanner...
        </div>
        <div id="scanControls" style="display:none;">
          <div class="opt-row">
            <span style="font-size:14px;">Couleur</span>
            <div>
              <button type="button" class="mini-btn active" id="scColor1">Couleur</button>
              <button type="button" class="mini-btn" id="scColor0">Noir &amp; blanc</button>
            </div>
          </div>
          <div class="opt-row">
            <span style="font-size:14px;">Résolution</span>
            <div>
              <button type="button" class="mini-btn" data-dpi="150">150 DPI</button>
              <button type="button" class="mini-btn active" data-dpi="200">200 DPI</button>
              <button type="button" class="mini-btn" data-dpi="300">300 DPI</button>
            </div>
          </div>
          <div style="margin-top:12px; display:flex; flex-direction:column; gap:8px;">
            <button type="button" class="primary-btn" id="scanPageBtn">📄 Numériser une page</button>
            <button type="button" class="primary-btn sec" id="scanFinalizeBtn" style="display:none;">
              ✅ Terminer et créer le PDF (<span id="scanPageCount">0</span> page(s))
            </button>
          </div>
        </div>
        <div class="status-box" id="scanStatus"></div>

        <div class="scan-result" id="scanResult">
          <div style="font-size:14px; font-weight:700; color:#6EE7B7;">✅ PDF numérisé prêt !</div>
          <label style="font-size:12px; color:#CBD5E1; display:block; margin-top:6px;">Nom du fichier :</label>
          <input type="text" id="scanFilename" value="document_numerise.pdf">
          <div class="btn-row" style="margin-top:8px;">
            <button type="button" class="primary-btn sec" id="scanPreviewBtn">👁️ Aperçu</button>
            <a id="scanDownloadLink" class="primary-btn" style="text-align:center; text-decoration:none; display:block;">⬇️ Télécharger</a>
          </div>
        </div>
      </div>
    </div>
  </div>

  <!-- MODAL APERÇU -->
  <div class="modal-bg" id="previewModal">
    <div class="modal">
      <div class="modal-top">
        <strong id="pvTitle" style="font-size:15px;">Aperçu du document</strong>
        <button type="button" class="mini-btn" id="pvCloseBtn">Fermer</button>
      </div>
      <div class="preview-box">
        <img id="pvImg" src="" alt="Aperçu">
      </div>
      <div class="nav-bar">
        <div>
          <button type="button" class="mini-btn" id="pvPrev">◀</button>
          <span id="pvPageInfo" style="font-size:13px; margin:0 8px;">Page 1 / 1</span>
          <button type="button" class="mini-btn" id="pvNext">▶</button>
        </div>
        <div>
          <button type="button" class="mini-btn" id="pvZoomOut">Zoom −</button>
          <button type="button" class="mini-btn" id="pvZoomReset">100%</button>
          <button type="button" class="mini-btn" id="pvZoomIn">Zoom +</button>
        </div>
      </div>
      <div class="range-box" id="pvRangeBox">
        <div style="font-size:13px; font-weight:700;">Pages à imprimer :</div>
        <div style="margin-top:6px; display:flex; gap:8px;">
          <button type="button" class="mini-btn active" id="pvAllPagesBtn">Toutes les pages</button>
          <button type="button" class="mini-btn" id="pvCustomPagesBtn">Pages spécifiques</button>
        </div>
        <input type="text" id="pvRangeInput" placeholder="Ex: 1-3, 5" style="display:none;">
      </div>
      <button type="button" class="primary-btn" id="pvSaveBtn">Valider la sélection</button>
    </div>
  </div>

  <footer>
    Créé par {{ author }}<br>{{ copyright }}
  </footer>

  <script>
    const TOKEN = {{ token_json | safe }};
    const MAX_BYTES = {{ max_bytes }};
    const MAX_COPIES = {{ max_copies }};

    let queue = [];
    let pollTimer = null;

    // Onglets
    const printPane = document.getElementById("printPane");
    const scanPane = document.getElementById("scanPane");
    document.getElementById("tabPrintBtn").onclick = () => {
      printPane.style.display = "block"; scanPane.style.display = "none";
      document.getElementById("tabPrintBtn").classList.add("active");
      document.getElementById("tabScanBtn").classList.remove("active");
    };
    document.getElementById("tabScanBtn").onclick = () => {
      printPane.style.display = "none"; scanPane.style.display = "block";
      document.getElementById("tabScanBtn").classList.add("active");
      document.getElementById("tabPrintBtn").classList.remove("active");
      checkScanner();
    };

    function showBox(id, kind, msg) {
      const el = document.getElementById(id);
      el.className = "status-box s-" + kind;
      el.textContent = msg;
      el.style.display = "block";
    }

    function statusClass(st) {
      if (st === "Imprimé") return "st-printed";
      if (st === "Impression en cours") return "st-printing";
      if (st === "En attente") return "st-pending";
      if (st.startsWith("Échec")) return "st-failed";
      return "st-ready";
    }

    function fmtSize(bytes) {
      if (bytes >= 1024 * 1024) return (bytes / (1024 * 1024)).toFixed(2) + " Mo";
      return Math.max(1, Math.round(bytes / 1024)) + " Ko";
    }

    async function apiJson(url, opts) {
      const res = await fetch(url, opts);
      let data = {};
      try { data = await res.json(); } catch (_) {}
      if (res.status === 403) {
        showBox("printStatus", "err", "Session expirée. Rechargez la page ou scannez le nouveau code QR.");
        showBox("scanStatus", "err", "Session expirée. Rechargez la page ou scannez le nouveau code QR.");
      }
      if (!res.ok && !data.error) {
        data.error = "Erreur serveur (" + res.status + ").";
      }
      return { res, data };
    }

    async function refreshQueue() {
      try {
        const { data } = await apiJson("/api/queue?t=" + encodeURIComponent(TOKEN));
        if (!data.ok) return;
        queue = data.items || [];
        renderQueue();
        const busy = data.phase === "PRINTING";
        if (busy && !pollTimer) {
          pollTimer = setInterval(refreshQueue, 900);
        } else if (!busy && pollTimer) {
          clearInterval(pollTimer);
          pollTimer = null;
        }
      } catch (err) {
        showBox("printStatus", "err", "Erreur réseau : impossible de contacter le kiosque.");
      }
    }

    function renderQueue() {
      const list = document.getElementById("queueList");
      list.innerHTML = "";
      if (queue.length === 0) {
        list.innerHTML = `<div style="text-align:center; color:#64748B; font-size:13px; padding:12px;">Aucun document dans la file d'attente.</div>`;
      }
      let anyReady = false, anySelReady = false;
      queue.forEach((it, idx) => {
        const printable = it.has_bytes && it.status !== "Impression en cours";
        if (printable) anyReady = true;
        if (printable && it.selected) anySelReady = true;

        const card = document.createElement("div");
        card.className = "q-item";
        const pagesTxt = it.page_range === "all" ? ("Toutes (" + it.pages + " p.)") : ("Pages : " + it.page_range + " / " + it.pages);
        card.innerHTML = `
          <div class="q-head">
            <label class="q-check">
              <input type="checkbox" ${it.selected ? "checked" : ""} data-act="sel">
              <div>
                <div class="q-name">${it.name}</div>
                <div class="q-meta">${it.fmt} • ${fmtSize(it.size)} • ${pagesTxt}</div>
              </div>
            </label>
            <span class="badge ${statusClass(it.status)}">${it.status}</span>
          </div>
          ${it.error_message ? `<div style="color:#FCA5A5;font-size:12px;margin-top:6px;">⚠️ ${it.error_message}</div>` : ""}
          <div class="q-controls">
            <button type="button" class="mini-btn" data-act="preview">👁️ Aperçu / Pages</button>
            <button type="button" class="mini-btn" data-act="cminus">−</button>
            <span style="font-size:12px;font-weight:700;">${it.copies} cop.</span>
            <button type="button" class="mini-btn" data-act="cplus">+</button>
            <button type="button" class="mini-btn ${it.color ? "active" : ""}" data-act="color">${it.color ? "Couleur" : "N&B"}</button>
            <button type="button" class="mini-btn ${it.duplex ? "active" : ""}" data-act="duplex">${it.duplex ? "Recto-verso" : "Recto"}</button>
            <button type="button" class="mini-btn" data-act="up" ${idx === 0 ? "disabled" : ""}>↑</button>
            <button type="button" class="mini-btn" data-act="down" ${idx === queue.length - 1 ? "disabled" : ""}>↓</button>
            <button type="button" class="mini-btn danger" data-act="del">🗑️</button>
          </div>
        `;
        card.querySelector('[data-act="sel"]').onchange = (e) => updateItem(it.item_id, { selected: e.target.checked });
        card.querySelector('[data-act="preview"]').onclick = () => openPreview(it);
        card.querySelector('[data-act="cminus"]').onclick = () => updateItem(it.item_id, { copies: Math.max(1, it.copies - 1) });
        card.querySelector('[data-act="cplus"]').onclick = () => updateItem(it.item_id, { copies: Math.min(MAX_COPIES, it.copies + 1) });
        card.querySelector('[data-act="color"]').onclick = () => updateItem(it.item_id, { color: !it.color });
        card.querySelector('[data-act="duplex"]').onclick = () => updateItem(it.item_id, { duplex: !it.duplex });
        card.querySelector('[data-act="up"]').onclick = () => moveItem(idx, -1);
        card.querySelector('[data-act="down"]').onclick = () => moveItem(idx, 1);
        card.querySelector('[data-act="del"]').onclick = () => removeItem(it.item_id);
        list.appendChild(card);
      });
      document.getElementById("printAllBtn").disabled = !anyReady;
      document.getElementById("printSelBtn").disabled = !anySelReady;
    }

    async function updateItem(itemId, patch) {
      await fetch("/api/queue/update/" + encodeURIComponent(itemId) + "?t=" + encodeURIComponent(TOKEN), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(patch),
      });
      refreshQueue();
    }

    async function moveItem(idx, delta) {
      const ids = queue.map(x => x.item_id);
      const target = idx + delta;
      if (target < 0 || target >= ids.length) return;
      [ids[idx], ids[target]] = [ids[target], ids[idx]];
      await fetch("/api/queue/reorder?t=" + encodeURIComponent(TOKEN), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ item_ids: ids }),
      });
      refreshQueue();
    }

    async function removeItem(itemId) {
      await fetch("/api/queue/remove/" + encodeURIComponent(itemId) + "?t=" + encodeURIComponent(TOKEN), {
        method: "DELETE",
      });
      refreshQueue();
    }

    document.getElementById("fileInput").onchange = async (e) => {
      const files = Array.from(e.target.files || []);
      if (!files.length) return;
      showBox("printStatus", "info", "Envoi de " + files.length + " document(s) en cours...");
      try {
        const fd = new FormData();
        fd.append("token", TOKEN);
        files.forEach(f => fd.append("files", f));
        const { data } = await apiJson("/api/queue/add?t=" + encodeURIComponent(TOKEN), { method: "POST", body: fd });
        if (data.ok) {
          showBox("printStatus", "ok", data.added + " document(s) ajouté(s) à la file.");
        } else {
          showBox("printStatus", "err", data.error || "Erreur lors de l'envoi.");
        }
      } catch (err) {
        showBox("printStatus", "err", "Erreur lors de l'envoi du fichier.");
      } finally {
        e.target.value = "";
        refreshQueue();
      }
    };

    async function triggerBatchPrint(mode) {
      showBox("printStatus", "info", "Lancement de l'impression en cours...");
      const res = await fetch("/api/queue/print?t=" + encodeURIComponent(TOKEN), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ mode }),
      });
      const data = await res.json();
      if (data.ok) {
        showBox("printStatus", "info", "🖨️ Impression lancée (" + data.count + " document(s)).");
      } else {
        showBox("printStatus", "err", "❌ " + (data.error || "Impossible de lancer l'impression."));
      }
      refreshQueue();
    }
    document.getElementById("printAllBtn").onclick = () => triggerBatchPrint("all");
    document.getElementById("printSelBtn").onclick = () => triggerBatchPrint("selected");

    // --- Aperçu & Plage de pages ---
    let pvItem = null, pvPage = 1, pvZoom = 1.0, pvIsScan = false, pvScanUrl = "";

    function openPreview(it) {
      pvIsScan = false;
      pvItem = it;
      pvPage = 1;
      pvZoom = 1.0;
      document.getElementById("pvTitle").textContent = it.name;
      document.getElementById("pvRangeBox").style.display = it.pages > 1 ? "block" : "none";
      document.getElementById("pvSaveBtn").style.display = it.pages > 1 ? "block" : "none";
      const isAll = !it.page_range || it.page_range === "all";
      document.getElementById("pvAllPagesBtn").classList.toggle("active", isAll);
      document.getElementById("pvCustomPagesBtn").classList.toggle("active", !isAll);
      document.getElementById("pvRangeInput").style.display = isAll ? "none" : "block";
      document.getElementById("pvRangeInput").value = isAll ? "" : it.page_range;
      loadPreviewPage();
      document.getElementById("previewModal").style.display = "flex";
    }

    function loadPreviewPage() {
      const img = document.getElementById("pvImg");
      img.style.transform = "scale(" + pvZoom + ")";
      if (pvIsScan) {
        img.src = pvScanUrl + "&page=" + pvPage;
        document.getElementById("pvPageInfo").textContent = "Page " + pvPage + " / " + pvItem.pages;
      } else {
        img.src = "/api/preview/" + encodeURIComponent(pvItem.item_id) + "?page=" + pvPage + "&t=" + encodeURIComponent(TOKEN);
        document.getElementById("pvPageInfo").textContent = "Page " + pvPage + " / " + pvItem.pages;
      }
    }

    document.getElementById("pvPrev").onclick = () => { if (pvPage > 1) { pvPage--; loadPreviewPage(); } };
    document.getElementById("pvNext").onclick = () => { if (pvPage < pvItem.pages) { pvPage++; loadPreviewPage(); } };
    document.getElementById("pvZoomIn").onclick = () => { pvZoom = Math.min(2.5, pvZoom + 0.25); loadPreviewPage(); };
    document.getElementById("pvZoomOut").onclick = () => { pvZoom = Math.max(0.6, pvZoom - 0.25); loadPreviewPage(); };
    document.getElementById("pvZoomReset").onclick = () => { pvZoom = 1.0; loadPreviewPage(); };
    document.getElementById("pvCloseBtn").onclick = () => { document.getElementById("previewModal").style.display = "none"; };
    document.getElementById("pvAllPagesBtn").onclick = () => {
      document.getElementById("pvAllPagesBtn").classList.add("active");
      document.getElementById("pvCustomPagesBtn").classList.remove("active");
      document.getElementById("pvRangeInput").style.display = "none";
    };
    document.getElementById("pvCustomPagesBtn").onclick = () => {
      document.getElementById("pvCustomPagesBtn").classList.add("active");
      document.getElementById("pvAllPagesBtn").classList.remove("active");
      document.getElementById("pvRangeInput").style.display = "block";
    };
    document.getElementById("pvSaveBtn").onclick = async () => {
      const isCustom = document.getElementById("pvCustomPagesBtn").classList.contains("active");
      const rangeVal = isCustom ? (document.getElementById("pvRangeInput").value.trim() || "all") : "all";
      const res = await fetch("/api/queue/update/" + encodeURIComponent(pvItem.item_id) + "?t=" + encodeURIComponent(TOKEN), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ page_range: rangeVal }),
      });
      const data = await res.json();
      if (!data.ok) { alert(data.error); return; }
      document.getElementById("previewModal").style.display = "none";
      refreshQueue();
    };

    // --- Numérisation WIA ---
    let scanColor = true, scanDpi = 200, lastScan = null;

    document.getElementById("scColor1").onclick = () => {
      scanColor = true;
      document.getElementById("scColor1").classList.add("active");
      document.getElementById("scColor0").classList.remove("active");
    };
    document.getElementById("scColor0").onclick = () => {
      scanColor = false;
      document.getElementById("scColor0").classList.add("active");
      document.getElementById("scColor1").classList.remove("active");
    };
    document.querySelectorAll("[data-dpi]").forEach(btn => {
      btn.onclick = () => {
        document.querySelectorAll("[data-dpi]").forEach(b => b.classList.remove("active"));
        btn.classList.add("active");
        scanDpi = parseInt(btn.dataset.dpi, 10);
      };
    });

    async function checkScanner() {
      try {
        const { data } = await apiJson("/api/scan/status?t=" + encodeURIComponent(TOKEN));
        if (!data.ok) {
          document.getElementById("scanAvailMsg").textContent = data.error || "Session expirée.";
          document.getElementById("scanControls").style.display = "none";
          return;
        }
        document.getElementById("scanAvailMsg").textContent = data.message || "";
        document.getElementById("scanControls").style.display = data.available ? "block" : "none";
        if (data.staged_pages > 0) {
          document.getElementById("scanPageCount").textContent = data.staged_pages;
          document.getElementById("scanFinalizeBtn").style.display = "block";
          document.getElementById("scanPageBtn").textContent = "➕ Ajouter une autre page";
        }
      } catch (err) {
        document.getElementById("scanAvailMsg").textContent = "Erreur de communication avec le serveur.";
        document.getElementById("scanControls").style.display = "none";
      }
    }

    document.getElementById("scanPageBtn").onclick = async () => {
      showBox("scanStatus", "info", "Numérisation en cours sur l'imprimante...");
      document.getElementById("scanPageBtn").disabled = true;
      try {
        const { data } = await apiJson("/api/scan/page?t=" + encodeURIComponent(TOKEN), {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ color: scanColor, dpi: scanDpi }),
        });
        if (data.ok) {
          showBox("scanStatus", "ok", "Page " + data.pages + " numérisée. Placez la page suivante ou terminez.");
          document.getElementById("scanPageCount").textContent = data.pages;
          document.getElementById("scanFinalizeBtn").style.display = "block";
          document.getElementById("scanPageBtn").textContent = "➕ Ajouter une autre page";
        } else {
          showBox("scanStatus", "err", "❌ " + (data.error || "Erreur de numérisation."));
        }
      } catch (err) {
        showBox("scanStatus", "err", "❌ Erreur réseau lors de la numérisation.");
      } finally {
        document.getElementById("scanPageBtn").disabled = false;
      }
    };

    document.getElementById("scanFinalizeBtn").onclick = async () => {
      const name = document.getElementById("scanFilename").value.trim() || "document_numerise.pdf";
      const res = await fetch("/api/scan/finalize?t=" + encodeURIComponent(TOKEN), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ filename: name }),
      });
      const data = await res.json();
      if (!data.ok) {
        showBox("scanStatus", "err", "❌ " + (data.error || "Erreur lors de la création du PDF."));
        return;
      }
      lastScan = data;
      document.getElementById("scanFinalizeBtn").style.display = "none";
      document.getElementById("scanPageBtn").textContent = "📄 Numériser une page";
      document.getElementById("scanFilename").value = data.filename;
      document.getElementById("scanDownloadLink").href = data.download_url;
      document.getElementById("scanResult").style.display = "block";
      showBox("scanStatus", "ok", "PDF prêt (" + data.pages + " page(s)). Lien temporaire actif.");
    };

    document.getElementById("scanFilename").onchange = async () => {
      if (!lastScan) return;
      const res = await fetch("/api/scan/rename/" + encodeURIComponent(lastScan.scan_id), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ token: lastScan.download_token, filename: document.getElementById("scanFilename").value }),
      });
      const data = await res.json();
      if (data.ok) document.getElementById("scanFilename").value = data.filename;
    };

    document.getElementById("scanPreviewBtn").onclick = () => {
      if (!lastScan) return;
      pvIsScan = true;
      pvItem = { pages: lastScan.pages, name: document.getElementById("scanFilename").value };
      pvPage = 1;
      pvZoom = 1.0;
      pvScanUrl = "/api/scan/preview/" + encodeURIComponent(lastScan.scan_id) + "?t=" + encodeURIComponent(lastScan.download_token);
      document.getElementById("pvTitle").textContent = pvItem.name;
      document.getElementById("pvRangeBox").style.display = "none";
      document.getElementById("pvSaveBtn").style.display = "none";
      loadPreviewPage();
      document.getElementById("previewModal").style.display = "flex";
    };

    refreshQueue();
  </script>
</body>
</html>
"""


def create_app(
    session: Session,
    config: Config = CONFIG,
    scanner: Optional[ScanSessionManager] = None,
    rate_limiter: Optional[RateLimiter] = None,
) -> Flask:
    """Crée et configure l'application Flask locale pour Impression Mobile."""
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = (config.max_upload_bytes * 4) + (128 * 1024)
    limiter = rate_limiter or RateLimiter(
        max_requests=config.rate_limit_per_minute, window_seconds=60.0
    )
    auth_limiter = RateLimiter(max_requests=8, window_seconds=60.0)
    scan_mgr = scanner or ScanSessionManager(
        scanner_name=config.scanner_name,
        retention_seconds=config.scan_retention_seconds,
    )

    @app.after_request
    def _security_headers(resp):
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        resp.headers["Content-Security-Policy"] = (
            "default-src 'self'; "
            "style-src 'self' 'unsafe-inline'; "
            "script-src 'self' 'unsafe-inline'; "
            "img-src 'self' data: blob:;"
        )
        return resp

    @app.errorhandler(413)
    def _too_large(_err):
        return (
            jsonify(
                ok=False,
                error=f"Fichier trop volumineux (maximum autorisé : {config.max_upload_mb} Mo).",
            ),
            413,
        )

    def _require_token(tok: str) -> bool:
        return session.verify_session_token(tok)

    @app.get("/health")
    def health():
        return jsonify(status="ok")

    @app.get("/favicon.png")
    def favicon_png():
        path = get_asset_path("favicon.png")
        if os.path.isfile(path):
            return send_file(path, mimetype="image/png")
        return Response(status=404)

    @app.get("/icon.png")
    def icon_png():
        path = get_asset_path("icon_256.png")
        if os.path.isfile(path):
            return send_file(path, mimetype="image/png")
        return Response(status=404)

    @app.get("/")
    def index():
        if not limiter.allow(_client_ip()):
            return (
                render_template_string(
                    ACCESS_CODE_HTML,
                    title=__title__,
                    subtitle=__subtitle__,
                    author=__author__,
                    copyright=__copyright__,
                    error="Trop de requêtes. Patientez quelques instants.",
                ),
                429,
            )

        token = request.args.get("t", "")
        if not _require_token(token):
            return render_template_string(
                ACCESS_CODE_HTML,
                title=__title__,
                subtitle=__subtitle__,
                author=__author__,
                copyright=__copyright__,
                error="",
            )

        return render_template_string(
            MOBILE_APP_HTML,
            title=__title__,
            subtitle=__subtitle__,
            author=__author__,
            copyright=__copyright__,
            token_json=_json.dumps(token),
            max_mb=config.max_upload_mb,
            max_bytes=config.max_upload_bytes,
            max_copies=config.max_copies,
        )

    @app.post("/auth/code")
    def auth_code():
        if not auth_limiter.allow(_client_ip()):
            return (
                render_template_string(
                    ACCESS_CODE_HTML,
                    title=__title__,
                    subtitle=__subtitle__,
                    author=__author__,
                    copyright=__copyright__,
                    error="Trop de tentatives. Patientez une minute avant de réessayer.",
                ),
                429,
            )
        code = request.form.get("code", "")
        tok = session.verify_access_code(code)
        if not tok:
            return (
                render_template_string(
                    ACCESS_CODE_HTML,
                    title=__title__,
                    subtitle=__subtitle__,
                    author=__author__,
                    copyright=__copyright__,
                    error="Code incorrect ou expiré. Vérifiez le code affiché sur l'écran du PC.",
                ),
                403,
            )
        return redirect(f"/?t={tok}")

    # --- File d'attente multi-documents -------------------------------------
    @app.get("/api/queue")
    def api_queue_list():
        tok = request.args.get("t", "")
        if not _require_token(tok):
            return jsonify(ok=False, error="Session expirée."), 403
        _, phase, items, msg, _, _ = session.snapshot()
        return jsonify(ok=True, phase=phase.value, message=msg, items=items)

    @app.post("/api/queue/add")
    def api_queue_add():
        if not limiter.allow(_client_ip()):
            return jsonify(ok=False, error="Trop de requêtes."), 429
        tok = request.form.get("token", "") or request.args.get("t", "")
        if not _require_token(tok):
            return jsonify(ok=False, error="Session expirée."), 403

        files = request.files.getlist("files") or request.files.getlist("file")
        if not files:
            return jsonify(ok=False, error="Aucun fichier sélectionné."), 400

        added = 0
        for up in files:
            if not up or not up.filename:
                continue
            raw = up.read(config.max_upload_bytes + 1)
            try:
                clean_name, mimetype, pages = validate_file_content(
                    raw,
                    up.filename,
                    accepted_extensions=config.accepted_extensions,
                    max_bytes=config.max_upload_bytes,
                )
                session.add_document(
                    data=raw,
                    name=clean_name,
                    mimetype=mimetype,
                    pages=pages,
                )
                added += 1
            except (ValidationError, ValueError, RuntimeError) as exc:
                return jsonify(ok=False, error=f"{up.filename} : {exc}"), 400

        return jsonify(ok=True, added=added, items=session.list_queue())

    @app.post("/api/queue/update/<item_id>")
    def api_queue_update(item_id: str):
        tok = request.args.get("t", "")
        if not _require_token(tok):
            return jsonify(ok=False, error="Session expirée."), 403
        payload = request.get_json(silent=True) or {}
        try:
            updated = session.update_item(
                item_id=item_id,
                copies=payload.get("copies"),
                color=payload.get("color"),
                duplex=payload.get("duplex"),
                page_range=payload.get("page_range"),
                selected=payload.get("selected"),
                max_copies=config.max_copies,
            )
            return jsonify(ok=True, item=updated)
        except Exception as exc:
            return jsonify(ok=False, error=str(exc)), 400

    @app.post("/api/queue/reorder")
    def api_queue_reorder():
        tok = request.args.get("t", "")
        if not _require_token(tok):
            return jsonify(ok=False, error="Session expirée."), 403
        payload = request.get_json(silent=True) or {}
        ids = payload.get("item_ids") or []
        try:
            items = session.reorder_queue(ids)
            return jsonify(ok=True, items=items)
        except Exception as exc:
            return jsonify(ok=False, error=str(exc)), 400

    @app.delete("/api/queue/remove/<item_id>")
    def api_queue_remove(item_id: str):
        tok = request.args.get("t", "")
        if not _require_token(tok):
            return jsonify(ok=False, error="Session expirée."), 403
        try:
            removed = session.remove_item(item_id)
            return jsonify(ok=removed)
        except Exception as exc:
            return jsonify(ok=False, error=str(exc)), 409

    @app.post("/api/queue/print")
    def api_queue_print():
        tok = request.args.get("t", "")
        if not _require_token(tok):
            return jsonify(ok=False, error="Session expirée."), 403
        payload = request.get_json(silent=True) or {}
        mode = payload.get("mode", "all")
        try:
            count = session.start_batch_print(mode=mode)
            return jsonify(ok=True, count=count)
        except (ValueError, RuntimeError) as exc:
            return jsonify(ok=False, error=str(exc)), 409

    @app.get("/api/preview/<item_id>")
    def api_preview(item_id: str):
        tok = request.args.get("t", "")
        if not _require_token(tok):
            return Response(status=403)
        found = session.get_item_bytes(item_id)
        if found is None:
            return Response(status=404)
        data, filename, _pages = found
        try:
            page_num = max(1, int(request.args.get("page", "1")))
        except ValueError:
            page_num = 1
        try:
            png_bytes = render_preview_png(data, filename, page_number=page_num)
            return Response(png_bytes, mimetype="image/png")
        except Exception:
            return Response(status=500)

    # --- Numérisation WIA ---------------------------------------------------
    @app.get("/api/scan/status")
    def api_scan_status():
        tok = request.args.get("t", "")
        if not _require_token(tok):
            return jsonify(ok=False, error="Session expirée."), 403
        st = get_scanner_status(config.scanner_name)
        return jsonify(
            ok=True,
            available=st.available,
            message=st.message,
            busy=scan_mgr.is_busy,
            staged_pages=scan_mgr.staged_page_count,
        )

    @app.post("/api/scan/page")
    def api_scan_page():
        tok = request.args.get("t", "")
        if not _require_token(tok):
            return jsonify(ok=False, error="Session expirée."), 403
        payload = request.get_json(silent=True) or {}
        color = bool(payload.get("color", True))
        dpi = int(payload.get("dpi", 200))
        try:
            count = scan_mgr.scan_next_page(color=color, dpi=dpi)
            return jsonify(ok=True, pages=count)
        except ScannerError as exc:
            return jsonify(ok=False, error=str(exc)), 409

    @app.post("/api/scan/finalize")
    def api_scan_finalize():
        tok = request.args.get("t", "")
        if not _require_token(tok):
            return jsonify(ok=False, error="Session expirée."), 403
        payload = request.get_json(silent=True) or {}
        filename = payload.get("filename", "document_numerise.pdf")
        try:
            doc = scan_mgr.finalize_pdf(filename)
            dl_url = f"/api/scan/download/{doc.scan_id}?t={doc.download_token}"
            return jsonify(
                ok=True,
                scan_id=doc.scan_id,
                download_token=doc.download_token,
                filename=doc.filename,
                pages=doc.page_count,
                download_url=dl_url,
            )
        except ScannerError as exc:
            return jsonify(ok=False, error=str(exc)), 400

    @app.post("/api/scan/rename/<scan_id>")
    def api_scan_rename(scan_id: str):
        payload = request.get_json(silent=True) or {}
        tok = payload.get("token", "")
        new_name = payload.get("filename", "")
        renamed = scan_mgr.rename_scan(scan_id, tok, new_name)
        if renamed is None:
            return jsonify(ok=False, error="Document numérisé introuvable ou expiré."), 404
        return jsonify(ok=True, filename=renamed)

    @app.get("/api/scan/preview/<scan_id>")
    def api_scan_preview(scan_id: str):
        tok = request.args.get("t", "")
        doc = scan_mgr.get_scan(scan_id, tok)
        if doc is None:
            return Response(status=404)
        try:
            page_num = max(1, int(request.args.get("page", "1")))
        except ValueError:
            page_num = 1
        png_bytes = render_preview_png(bytes(doc.pdf_bytes), doc.filename, page_number=page_num)
        return Response(png_bytes, mimetype="image/png")

    @app.get("/api/scan/download/<scan_id>")
    def api_scan_download(scan_id: str):
        tok = request.args.get("t", "")
        doc = scan_mgr.get_scan(scan_id, tok)
        if doc is None:
            return Response("Lien expiré ou document supprimé.", status=404)
        return Response(
            bytes(doc.pdf_bytes),
            mimetype="application/pdf",
            headers={
                "Content-Disposition": f'attachment; filename="{doc.filename}"',
            },
        )

    return app
