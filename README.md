# Impression Mobile

**Imprimez et numérisez vos documents simplement.**

**Créé par Younes Mahboubi**  
Copyright © 2026 Younes Mahboubi. All rights reserved.

---

## 1. Présentation

**Impression Mobile** transforme un PC Windows relié à une imprimante multifonction en une borne libre-service **100 % gratuite, sécurisée et entièrement en français**.

- **Aucun Wi-Fi de bureau requis** : fonctionne depuis un téléphone en **4G / LTE / 5G**.
- **Aucune application ni compte à créer** : tout se fait dans le navigateur du téléphone (Safari, Chrome, etc.).
- **Deux façons d'y accéder** :
  1. **Scanner le code QR** affiché à l'écran.
  2. **Sans scanner** : saisir l'adresse courte affichée sous le code QR, puis entrer le **code numérique à 6 chiffres**.
- **File d'attente multi-documents & impression par lot** : envoyez plusieurs fichiers, prévisualisez les pages, choisissez les plages de pages, réorganisez l'ordre et imprimez tout ou une sélection.
- **Numérisation vers téléphone (Scanner WIA)** : numérisez un document papier en PDF multipage depuis l'imprimante et téléchargez-le directement sur votre téléphone via un lien temporaire sécurisé.
- **Confidentialité totale** : tous les documents restent uniquement en mémoire vive (RAM) et sont effacés automatiquement après impression, téléchargement ou expiration.

---

## 2. Prérequis

- **Windows 10 ou Windows 11**.
- **Python 3.10+** (cocher *« Add Python to PATH »* à l'installation).
- **Connexion Internet sur le PC** (Ethernet ou Wi-Fi) et **4G/5G ou Internet sur le téléphone**.
- **Imprimante Windows** installée (et pilote **WIA** installé si vous souhaitez utiliser la numérisation).

---

## 3. Lancement rapide (en 1 clic)

1. Extrayez le dossier sur le PC du bureau.
2. Double-cliquez sur **`run.bat`**.
3. Au premier démarrage, `run.bat` installe automatiquement les dépendances Python et télécharge `cloudflared.exe` si nécessaire.
4. L'écran plein écran **Impression Mobile** s'ouvre avec le code QR, l'adresse web publique et le code à 6 chiffres.

---

## 4. Utilisation par les employés

### Imprimer un ou plusieurs documents
1. Scannez le **code QR** (ou ouvrez l'adresse affichée et tapez le **code à 6 chiffres**).
2. Choisissez **Imprimer un document**.
3. Ajoutez un ou plusieurs fichiers (**PDF, JPG, PNG**).
4. Pour chaque document, vous pouvez :
   - Cliquer sur **Aperçu / Pages** pour feuilleter les pages, zoomer et choisir *Toutes les pages* ou *Pages spécifiques* (ex. `1-3, 5`).
   - Régler le nombre de copies, Couleur / Noir & blanc, Recto / Recto-verso.
   - Réorganiser l'ordre (`↑` / `↓`) ou supprimer un fichier.
5. Cliquez sur **Imprimer tout** ou **Imprimer la sélection**.
6. Suivez les statuts en direct (*En attente*, *Prêt à imprimer*, *Impression en cours*, *Imprimé*, *Échec de l’impression*).

### Numériser un document (Scanner)
1. Ouvrez l'onglet **Scanner un document**.
2. Choisissez **Couleur / Noir & blanc** et la **résolution** (150, 200 ou 300 DPI).
3. Cliquez sur **Numériser une page** (ajoutez d'autres pages si besoin).
4. Cliquez sur **Terminer et créer le PDF**.
5. Vous pouvez **prévisualiser**, **renommer** le PDF et le **télécharger** sur votre téléphone. Le fichier est automatiquement supprimé de la mémoire après quelques minutes.

> **Remarque sur les pilotes de scanner :** Impression Mobile utilise l'interface standard **Windows WIA** (*Windows Image Acquisition*). Si votre imprimante ne dispose pas d'un pilote WIA ou n'est qu'une imprimante sans scanner, l'application l'indique clairement en français sans bloquer l'impression. Pour diagnostiquer le scanner sur le PC : `python -m kiosk.scanner`.

---

## 5. Paramètres, raccourcis et dépannage 4G/5G

- **`Ctrl + Maj + S`** (ou bouton **Paramètres**) : choisir l'imprimante, le scanner WIA, le mode plein écran, ou basculer le fournisseur de tunnel.
- **`Ctrl + Maj + Q`** (ou bouton **Quitter**) : fermeture protégée du kiosque.
- **Si `trycloudflare.com` ne se résout pas sur votre 4G/5G (`ERR_NAME_NOT_RESOLVED`)** : certains opérateurs mobiles filtrent les sous-domaines `trycloudflare.com`. Ouvrez **Paramètres** (`Ctrl + Maj + S`) et sélectionnez **Pinggy SSH (secours 4G/5G)** comme fournisseur de tunnel.

---

## 6. Générer l'exécutable Windows (`.exe`)

Double-cliquez sur **`build_exe.bat`** pour générer **`dist\ImpressionMobile.exe`** avec son icône officielle et les métadonnées *Propriétés* (**Créé par Younes Mahboubi**).
