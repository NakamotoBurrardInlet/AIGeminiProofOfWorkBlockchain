# Proof of A.I. Algorithm (PoAIA) v2.0 — Core Node, Wallet, Miner & Explorer

[English](#english-documentation) | [Français](#documentation-fran%C3%A7aise)

---

<a name="english-documentation"></a>

## 🇬🇧 English Documentation

### Table of Contents

 1. [Overview](#1-overview)
 2. [Key Features & v2.0 Upgrades](#2-key-features--v20-upgrades)
 3. [Architecture & File Breakdown](#3-architecture--file-breakdown)
 4. [Cryptography & Consensus Specifications](#4-cryptography--consensus-specifications)
 5. [Hybrid Difficulty Controller (Bitcoin + AI Swirl)](#5-hybrid-difficulty-controller-bitcoin--ai-swirl)
 6. [Prerequisites & Clean Installation](#6-prerequisites--clean-installation)
 7. [Running the Node (GUI, Software & Headless Modes)](#7-running-the-node-gui-software--headless-modes)
 8. [Multi-Node P2P Network Testing](#8-multi-node-p2p-network-testing)
 9. [GUI Walkthrough & Features](#9-gui-walkthrough--features)
10. [`.mccos` Proof Stamps & Database Schema](#10-mccos-proof-stamps--database-schema)
11. [Troubleshooting](#11-troubleshooting)
12. [Security & Disclaimer](#12-security--disclaimer)

---

### 1. Overview

**Proof of A.I. Algorithm (PoAIA) v2.0** is a full-stack, educational and experimental Bitcoin-formulated blockchain node built in Python 3.14 and **PyQt6**. It combines real Bitcoin-style cryptographic security (double-SHA256 Proof-of-Work, `secp256k1` ECDSA signatures, Base58Check addresses, UTXO accounting, Merkle trees, and Median-Time-Past-11) with a consensus-bounded **Artificial Intelligence Difficulty Oracle** powered by the Google Gemini API (`google-genai` v3.12+) or an offline deterministic heuristic fallback.

The desktop interface uses a **100% GPU-free pure raster renderer** (`QWidget` + `QPainter`), eliminating OpenGL crashes, `xcb` plugin segfaults, and C-extension image bridge failures across Linux, macOS, Windows, VMs, and headless servers.

---

### 2. Key Features & v2.0 Upgrades

* **Zero-GPU Lightweight PyQt6 GUI**:
  * Automatic `_bootstrap_qt_environment()` runs before importing `PyQt6`, forcing CPU raster paths (`QT_XCB_GL_INTEGRATION=none`, `QT_QUICK_BACKEND=software`, `LIBGL_ALWAYS_SOFTWARE=1`), removing conflicting Qt5 environment overrides, and locating the correct `Qt6/plugins/platforms` directory.
  * Pure `QPainter` **live dual-curve Difficulty Chart** (Bitcoin Base Difficulty vs. PoAIA Final Difficulty + AI Swirl multiplier bars).
  * Pure `QImage` / `QPainter` **QR code generation** (no Pillow/ImageQt C-extension dependency required to render QR codes).
  * Safe automatic fallback to `offscreen` mode or `--headless` CLI daemon mode.
* **Bitcoin-Formulated Consensus**:
  * **Double-SHA256 (`dsha256`)** Proof-of-Work block header hashing.
  * **Median-Time-Past (MTP-11)** timestamp validation (BIP-113 style) to prevent timestamp manipulation during difficulty retargeting.
  * **SPV Merkle Inclusion Proofs** (`compute_merkle_proof` & `verify_merkle_proof`) verifiable directly inside the Blockchain Explorer.
  * **Dust Limit Protection (`546` sats)** on all transaction outputs.
  * **Exact Integer Atomic Accounting**: `1.00000000 %AIA% = 100,000,000 sats`.
  * **Heaviest-Chain Fork Choice**: Nodes evaluate cumulative Proof-of-Work weight rather than raw block height.
* **Real Wallets & Key Management**:
  * `secp256k1` ECDSA key generation, DER signing, and verification via `cryptography` (OpenSSL 3.0+).
  * Base58Check addresses (version byte `0x17`, starting with `A...`) using `BLAKE2b-160(SHA-256(pubkey))` for cross-platform compatibility when OpenSSL disables legacy `RIPEMD-160`.
  * **WIF (Wallet Import Format)** export and import for compressed private keys (`0x97` prefix).
  * Optional PKCS#8 passphrase encryption at rest.
* **Multi-Threaded PoW Mining**:
  * Non-overlapping strided nonce grinding across `1` to `4` CPU threads (`ThreadPoolExecutor`). Because OpenSSL releases the Python GIL during `SHA-256`, multi-threading scales throughput cleanly.
* **Chunked Asyncio TCP P2P Networking**:
  * No 500-block sync ceiling (`GET_BLOCKS` / `BLOCKS` chunks of 200 blocks).
  * Self-connection and duplicate `node_id` prevention.
  * Real-time `PING`/`PONG` latency measurement and byte counters (`TX`/`RX`).
* **Python 3.14 Clean**:
  * Timezone-aware UTC timestamps throughout (`datetime.now(timezone.utc)`).
  * Bounded ring-buffered terminal logs (`MAX_LOG_ENTRIES = 5000`, GUI max 1500 blocks).

---

### 3. Architecture & File Breakdown

| File | Purpose |
| :--- | :--- |
| `requirements.txt` | Pinned minimum versions for `PyQt6`, `cryptography`, `google-genai`, and `qrcode`. |
| `wallet_crypto.py` | Low-level cryptography: `secp256k1`, ECDSA DER sign/verify, Base58Check, WIF import/export, `dsha256`, Merkle roots, and SPV proofs. |
| `blockchain_core.py` | Protocol constants, MTP-11, compact `nBits` ↔ 256-bit target conversion, `Transaction`, `BlockHeader`, `Block`, deterministic Genesis Block `#0`, `DifficultyController`, and full `verify_block()` consensus validation. |
| `blockchain_db.py` | Thread-safe SQLite WAL persistence for blocks, transactions, UTXOs, wallets, mempool, peers, AI difficulty telemetry, and isolated per-node `.mccos` proof files. |
| `p2p_network.py` | Asyncio TCP P2P server/client supporting `HELLO`, `VERACK`, `PING`/`PONG`, chunked `GET_BLOCKS`/`BLOCKS`, `INV_BLOCK`, and `INV_TX`. |
| `ai_algo_engine.py` | Async mining loop, strided multi-thread `dsha256` nonce grinding, interruptible cooldown wait, and EMA-smoothed hashrate tracking. |
| `ai_algo_manager.py` | Orchestrator linking the database, wallet manager, WIF tools, SPV verifier, Gemini AI oracle (`google-genai`), P2P node, and GUI/CLI logger. |
| `main_gui.py` | Qt6 environment bootstrapper, pure-`QPainter` difficulty chart & QR widgets, full tabbed PyQt6 desktop wallet/explorer, and `--headless` CLI daemon mode. |

---

### 4. Cryptography & Consensus Specifications

* **Symbol**: `%AIA%`
* **Atomic Unit**: `1 %AIA% = 100,000,000 sats`
* **Initial Block Subsidy**: `5.00000000 %AIA%`
* **Halving Interval**: Every `210,000` blocks
* **Deterministic Luck Modifier**: `±15.00%` (`±1500` bps), deterministically derived from `SHA-256(prev_block_hash + ":" + ai_proof_hash)` so every node can independently verify coinbase rewards.
* **Minimum Transaction Fee**: `1,000 sats` (`0.00001000 %AIA%`)
* **Dust Output Limit**: `546 sats` (sub-dust change is absorbed into the miner fee)
* **MTP Window**: `11` blocks (each new block timestamp must be strictly greater than the median of the previous 11 block timestamps)
* **Max Future Drift**: `7,200` seconds (2 hours)
* **Genesis Timestamp**: `1766448000` (fixed UTC epoch for identical Genesis `#0` across all nodes)
* **Genesis Compact Bits**: `0x1F0FFFFF` (clamped between `0x1D0FFFFF` hardest and `0x1F3FFFFF` easiest)
* **Protocol Version**: `2`

---

### 5. Hybrid Difficulty Controller (Bitcoin + AI Swirl)

Every block's target difficulty is computed in two stages:

1. **Smoothed Bitcoin Base Difficulty**:
   * Uses a weighted average step ratio over the last `RETARGET_WINDOW = 10` headers (newer blocks carry slightly higher weight).
   * Clamped between `0.50x` and `2.00x` per adjustment window.
   * Applies full adjustment at retarget boundaries (`height % 10 == 0`) and gentle `25%` damping in between to avoid difficulty cliffs.
2. **Consensus-Bounded AI Swirl Multiplier (`[0.75x .. 1.35x]`)**:
   * **Live Gemini Oracle**: Queries active Gemini models (`gemini-3.5-flash-lite`, `gemini-3.8-flash`, `gemini-4-hydrogen`, `gemini-4-neon`) with recent solve time, base difficulty, previous hash, and mempool backlog. Expects strict compact JSON containing `ai_multiplier`, `proof_signature`, and a 1-sentence `reason`.
   * **Offline Heuristic Fallback**: If no API key is provided, the network is unreachable, or `local-heuristic-only` is selected, the node deterministically computes the swirl factor from the last 4 hex characters of `prev_block_hash`, recent average solve time, and mempool pressure.
   * Regardless of the source, **every node strictly enforces** `0.75 <= ai_difficulty_factor <= 1.35`.

---

### 6. Prerequisites & Clean Installation

Use a **dedicated Python virtual environment (`.venv`)** to prevent `PyQt6` from colliding with system `apt` `python3-pyqt5` packages.

#### Ubuntu 26.04 / Debian / Linux Mint

```bash
# 1. Install Qt6 XCB runtime libraries
sudo apt update
sudo apt install -y python3-venv libxcb-cursor0 libxcb-xinerama0 libxcb-icccm4 \
  libxcb-image0 libxcb-keysyms1 libxcb-randr0 libxcb-render-util0 libxcb-shape0 \
  libxcb-xfixes0 libxkbcommon-x11-0

# 2. Create and activate isolated virtual environment
cd ~/Desktop/PythonBlockchainAIProof
rm -rf .venv
python3 -m venv .venv
source .venv/bin/activate

# 3. Install dependencies
pip install --upgrade pip
pip install -r requirements.txt
```

#### Arch Linux / CachyOS

```bash
sudo pacman -S --needed qt6-base xcb-util-cursor libxkbcommon-x11 python
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
```

*(Optional)* To decode QR codes from image files inside the GUI, install:

```bash
pip install Pillow pyzbar
sudo apt install -y libzbar0   # Ubuntu/Debian
```

---

### 7. Running the Node (GUI, Software & Headless Modes)

#### Command-Line Flags

| Flag | Default | Description |
| :--- | :--- | :--- |
| `--db` | `poaia_blockchain.db` | Path to SQLite blockchain database file. |
| `--host` | `127.0.0.1` | P2P TCP listen host interface. |
| `--port` | `18333` | P2P TCP listen port. |
| `--block-time` | `5` | Target block cycle time in seconds (`1–300`). |
| `--threads` | `1` | PoW CPU mining threads (`1–4`). |
| `--peer` | *(none)* | Bootstrap peer `host:port` (can be repeated). |
| `--renderer` | `auto` | Qt6 display backend: `auto`, `software`, `xcb`, `wayland`, `offscreen`. |
| `--headless` | `false` | Run node strictly as a CLI daemon with zero GUI. |

#### Examples

```bash
# Standard lightweight PyQt6 GUI (2 CPU threads, 5s target blocks)
source .venv/bin/activate
python3 main_gui.py --db poaia_v2_node1.db --port 18333 --block-time 5 --threads 2

# Force pure software XCB raster mode
python3 main_gui.py --db poaia_v2_node1.db --port 18333 --renderer software

# Zero-GUI headless mining node (ideal for SSH / servers)
python3 main_gui.py --db poaia_v2_node1.db --port 18333 --headless

# With live Gemini AI Oracle via environment variable
export GEMINI_API_KEY="your_api_key_here"
python3 main_gui.py --db poaia_v2_node1.db --port 18333 --threads 2
```

---

### 8. Multi-Node P2P Network Testing

Open two terminals inside your project folder:

**Terminal 1 (Seed Node):**

```bash
source .venv/bin/activate
python3 main_gui.py --db poaia_v2_node1.db --port 18333 --block-time 5 --threads 2
```

**Terminal 2 (Peer Node):**

```bash
source .venv/bin/activate
python3 main_gui.py --db poaia_v2_node2.db --port 18334 --peer 127.0.0.1:18333 --block-time 5 --threads 1
```

Click **START AI ALGORITHM** in both windows. Node 2 connects to Node 1 over TCP, verifies the Genesis `#0` hash, synchronizes via chunked `GET_BLOCKS` / `BLOCKS`, and races to mine new blocks. Whenever one node solves a block first, the other preempts its current PoW slice, validates the incoming block (PoW + MTP-11 + Merkle root + ECDSA), and moves to the next height.

---

### 9. GUI Walkthrough & Features

1. **Top Wallet Panel**: Shows active Base58Check address, copy button, confirmed spendable balance, current difficulty, live hashrate (`H/s`), block height, total supply & UTXO count, connected peers, live QR code, **Send Token (TX)**, and **Scan / Paste QR**.
2. **API & Engine Bar**: Enter an optional Gemini API key, select the AI model (or `local-heuristic-only`), click **Load Key**, and click **START AI ALGORITHM** / **STOP ALGORITHM**.
3. **Live Terminal Tab**: Displays the latest AI retarget rationale and color-coded node events (teal = consensus/P2P, gold = wallet/AI, red = errors/preemptions). Export logs as `.json`, `.csv`, or `.log`.
4. **Blockchain Explorer Tab**: Lists recent blocks. **Double-click any row** to inspect the full header, Merkle root, transactions, and `.mccos` proof file. Click **Verify TX SPV Proof** to run an independent Merkle inclusion proof check on any confirmed TXID.
5. **Wallets & Mempool Tab**: Create new `secp256k1` addresses (optionally passphrase-encrypted), switch active mining/spending wallet, **Export WIF**, **Import WIF**, and monitor pending mempool transactions.
6. **P2P & AI Telemetry Tab**: Connect to peers dynamically, adjust target block time & CPU threads live, run a **Verify Full Chain** audit (`MTP-11` + `PoW` + `ECDSA`), view real-time **QPainter** BTC vs. PoAIA difficulty curves with AI swirl bars, and inspect per-block AI telemetry.

---

### 10. `.mccos` Proof Stamps & Database Schema

Each node stores isolated proof stamps in `mccos_stamps/<db_stem>/PoAIA_B<height>_<timestamp>_<hash8>.mccos`. Every stamp records the block hash (hex + 32-bit binary prefix), Merkle root, `nBits`, full 256-bit target hex, nonce, BTC base difficulty, AI multiplier, AI model ID, proof hash/excerpt, luck bps, solve time, and nonce attempts.

The SQLite database runs in **WAL mode** (`PRAGMA journal_mode=WAL;`) with foreign keys enabled and includes tables for `blocks`, `transactions`, `utxos`, `wallets`, `mempool`, `ai_difficulty_log`, and `peers`.

---

### 11. Troubleshooting

* **`Could not find the Qt platform plugin "xcb"`**: Install `libxcb-cursor0` and the other XCB runtime libraries listed in Section 6, and run inside `.venv`.
* **Segmentation Fault on startup**: Usually caused by mixing system `apt` `python3-pyqt5` with `pip` `PyQt6`. Delete `.venv`, recreate it cleanly, and ensure no Qt5 paths are exported in `QT_PLUGIN_PATH`.
* **Running without a display (SSH / Docker)**: Use `--renderer offscreen` or `--headless`.
* **Database Genesis mismatch after upgrading from v1**: v2.0 uses `PROTOCOL_VERSION = 2` with MTP-11. Always start with a fresh database filename (e.g., `--db poaia_v2_node1.db`).

---

### 12. Security & Disclaimer

PoAIA v2.0 is an **educational and experimental blockchain project**. Do not store real-world value or reuse sensitive production passwords with this software. Always keep exported **WIF private keys** strictly confidential—anyone with a WIF key can spend all funds associated with that address.

---

<a name="documentation-française"></a>

## 🇫🇷 Documentation Française

### Table des matières

 1. [Présentation générale](#1-pr%C3%A9sentation-g%C3%A9n%C3%A9rale)
 2. [Fonctionnalités clés et nouveautés v2.0](#2-fonctionnalit%C3%A9s-cl%C3%A9s-et-nouveaut%C3%A9s-v20)
 3. [Architecture et description des fichiers](#3-architecture-et-description-des-fichiers)
 4. [Spécifications cryptographiques et de consensus](#4-sp%C3%A9cifications-cryptographiques-et-de-consensus)
 5. [Contrôleur de difficulté hybride (Bitcoin + AI Swirl)](#5-contr%C3%B4leur-de-difficult%C3%A9-hybride-bitcoin--ai-swirl)
 6. [Prérequis et installation propre](#6-pr%C3%A9requis-et-installation-propre)
 7. [Lancer le nœud (GUI, Software et Headless)](#7-lancer-le-n%C5%93ud-gui-software-et-headless)
 8. [Test réseau P2P multi-nœuds](#8-test-r%C3%A9seau-p2p-multi-n%C5%93uds)
 9. [Guide de l'interface graphique](#9-guide-de-linterface-graphique)
10. [Preuves `.mccos` et schéma de base de données](#10-preuves-mccos-et-sch%C3%A9ma-de-base-de-donn%C3%A9es)
11. [Dépannage](#11-d%C3%A9pannage)
12. [Sécurité et avertissement](#12-s%C3%A9curit%C3%A9-et-avertissement)

---

### 1. Présentation générale

**Proof of A.I. Algorithm (PoAIA) v2.0** est un nœud blockchain complet, expérimental et pédagogique, formulé selon les principes de Bitcoin et développé en Python 3.14 avec **PyQt6**. Il associe une cryptographie authentique de type Bitcoin (Preuve de Travail double-SHA256, signatures ECDSA `secp256k1`, adresses Base58Check, comptabilité UTXO, arbres de Merkle et règle *Median-Time-Past-11*) à un **Oracle de difficulté par Intelligence Artificielle** borné par le consensus, alimenté par l'API Google Gemini (`google-genai` v3.12+) ou par une heuristique déterministe locale hors ligne.

L'interface de bureau repose sur un **moteur de rendu matriciel (raster) 100 % sans GPU** (`QWidget` + `QPainter`), éliminant les plantages OpenGL, les erreurs de segmentation `xcb` et les problèmes de pilotes graphiques sur Linux, macOS, Windows, machines virtuelles et serveurs sans écran.

---

### 2. Fonctionnalités clés et nouveautés v2.0

* **Interface PyQt6 légère sans GPU** :
  * `_bootstrap_qt_environment()` s'exécute avant l'import de `PyQt6` : force le rendu logiciel CPU (`QT_XCB_GL_INTEGRATION=none`, `QT_QUICK_BACKEND=software`, `LIBGL_ALWAYS_SOFTWARE=1`), nettoie les variables Qt5 conflictuelles et détecte automatiquement le bon dossier `Qt6/plugins/platforms`.
  * **Graphique de difficulté à double courbe en temps réel** dessiné en pur `QPainter` (difficulté de base Bitcoin vs difficulté finale PoAIA + barres *AI Swirl*).
  * **Génération de QR code** en pur `QImage` / `QPainter` (sans dépendance C `Pillow`/`ImageQt`).
  * Repli automatique sécurisé vers `offscreen` ou le mode démon CLI `--headless`.
* **Consensus formulé sur Bitcoin** :
  * Preuve de Travail **double-SHA256 (`dsha256`)**.
  * Validation d'horodatage **Median-Time-Past (MTP-11)** (type BIP-113) contre la manipulation temporelle.
  * **Preuves d'inclusion Merkle SPV** (`compute_merkle_proof` et `verify_merkle_proof`) vérifiables directement dans l'explorateur.
  * **Protection contre la poussière (*Dust Limit* : `546` sats)**.
  * **Comptabilité atomique exacte en entiers** : `1.00000000 %AIA% = 100 000 000 sats`.
  * **Choix de chaîne par travail cumulé** (*heaviest-chain rule*).
* **Portefeuilles réels et gestion des clés** :
  * Génération de clés `secp256k1`, signatures ECDSA DER et vérification via `cryptography` (OpenSSL 3.0+).
  * Adresses Base58Check (préfixe `0x17`, commençant par `A...`) via `BLAKE2b-160(SHA-256(pubkey))` pour éviter les builds OpenSSL 3 sans `RIPEMD-160`.
  * **Export et import WIF (Wallet Import Format)** pour clés privées compressées (préfixe `0x97`).
  * Chiffrement PKCS#8 optionnel par phrase secrète.
* **Minage PoW multi-thread** :
  * Recherche de nonce segmentée sans chevauchement sur `1` à `4` threads CPU (`ThreadPoolExecutor`). OpenSSL libérant le GIL Python lors des calculs `SHA-256`, le débit augmente efficacement.
* **Réseau P2P TCP asynchrone fragmenté** :
  * Synchronisation par lots (`GET_BLOCKS` / `BLOCKS` de 200 blocs, sans limite fixe de 500 blocs).
  * Prévention des auto-connexions et doublons `node_id`.
  * Mesure de latence `PING`/`PONG` et compteurs d'octets `TX`/`RX`.
* **Compatible Python 3.14** :
  * Horodatages UTC conscients du fuseau horaire (`datetime.now(timezone.utc)`).
  * Journalisation bornée en mémoire (`MAX_LOG_ENTRIES = 5000`).

---

### 3. Architecture et description des fichiers

| Fichier | Rôle |
| :--- | :--- |
| `requirements.txt` | Versions minimales pour `PyQt6`, `cryptography`, `google-genai` et `qrcode`. |
| `wallet_crypto.py` | Primitives cryptographiques : `secp256k1`, signatures ECDSA DER, Base58Check, import/export WIF, `dsha256`, racines de Merkle et preuves SPV. |
| `blockchain_core.py` | Constantes du protocole, MTP-11, conversion `nBits` ↔ cible 256 bits, `Transaction`, `BlockHeader`, `Block`, Bloc Genesis `#0` déterministe, `DifficultyController` et validation complète `verify_block()`. |
| `blockchain_db.py` | Base SQLite WAL thread-safe (blocs, transactions, UTXOs, portefeuilles, mempool, pairs, télémétrie IA) et fichiers `.mccos` isolés par nœud. |
| `p2p_network.py` | Serveur/client TCP asyncio P2P gérant `HELLO`, `VERACK`, `PING`/`PONG`, `GET_BLOCKS`/`BLOCKS`, `INV_BLOCK` et `INV_TX`. |
| `ai_algo_engine.py` | Boucle asynchrone de minage, recherche de nonce multi-thread `dsha256`, pause interruptible et lissage EMA du hashrate. |
| `ai_algo_manager.py` | Orchestrateur reliant la base SQLite, les portefeuilles, WIF, la vérification SPV, l'oracle Gemini (`google-genai`), le réseau P2P et les journaux. |
| `main_gui.py` | Initialisation Qt6 sans GPU, graphique `QPainter`, QR codes natifs, interface PyQt6 complète à onglets et mode `--headless`. |

---

### 4. Spécifications cryptographiques et de consensus

* **Symbole** : `%AIA%`
* **Unité atomique** : `1 %AIA% = 100 000 000 sats`
* **Récompense initiale de bloc** : `5.00000000 %AIA%`
* **Intervalle de division (*halving*)** : Tous les `210 000` blocs
* **Facteur de chance déterministe** : `±15.00 %` (`±1500` bps), calculé depuis `SHA-256(prev_block_hash + ":" + ai_proof_hash)` et vérifiable par chaque nœud.
* **Frais de transaction minimum** : `1 000 sats` (`0.00001000 %AIA%`)
* **Seuil de poussière (*dust limit*)** : `546 sats`
* **Fenêtre MTP** : `11` blocs
* **Dérive future maximale** : `7 200` secondes (2 heures)
* **Horodatage Genesis** : `1766448000` (identique sur tous les nœuds)
* **Bits compacts Genesis** : `0x1F0FFFFF` (bornés entre `0x1D0FFFFF` et `0x1F3FFFFF`)
* **Version du protocole** : `2`

---

### 5. Contrôleur de difficulté hybride (Bitcoin + AI Swirl)

La difficulté finale de chaque bloc est calculée en deux étapes :

1. **Difficulté de base Bitcoin lissée** :
   * Moyenne pondérée des temps d'intervalle sur les `RETARGET_WINDOW = 10` derniers en-têtes.
   * Bornée entre `0.50x` et `2.00x` par ajustement.
   * Ajustement complet aux frontières de cycle (`height % 10 == 0`) et amortissement doux de `25 %` entre deux cycles.
2. **Multiplicateur AI Swirl borné (`[0.75x .. 1.35x]`)** :
   * **Oracle Gemini en direct** : Interroge les modèles Gemini actifs (`gemini-3.5-flash-lite`, `gemini-3.8-flash`, `gemini-4-hydrogen`, `gemini-4-neon`) avec le temps moyen de résolution, la difficulté de base, le hash précédent et la taille du mempool. Attend une réponse JSON stricte.
   * **Heuristique déterministe hors ligne** : En l'absence de clé API ou en mode `local-heuristic-only`, calcule le multiplicateur à partir de l'entropie du hash précédent, de la vitesse moyenne et de la charge du mempool.
   * Dans tous les cas, **chaque nœud impose strictement** `0.75 <= ai_difficulty_factor <= 1.35`.

---

### 6. Prérequis et installation propre

Utilisez un **environnement virtuel Python dédié (`.venv`)** afin d'éviter tout conflit entre `PyQt6` et d'éventuels paquets système `python3-pyqt5`.

#### Ubuntu 26.04 / Debian / Linux Mint

```bash
sudo apt update
sudo apt install -y python3-venv libxcb-cursor0 libxcb-xinerama0 libxcb-icccm4 \
  libxcb-image0 libxcb-keysyms1 libxcb-randr0 libxcb-render-util0 libxcb-shape0 \
  libxcb-xfixes0 libxkbcommon-x11-0

cd ~/Desktop/PythonBlockchainAIProof
rm -rf .venv
python3 -m venv .venv
source .venv/bin/activate

pip install --upgrade pip
pip install -r requirements.txt
```

#### Arch Linux / CachyOS

```bash
sudo pacman -S --needed qt6-base xcb-util-cursor libxkbcommon-x11 python
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
```

*(Optionnel)* Pour lire des QR codes depuis des fichiers image :

```bash
pip install Pillow pyzbar
sudo apt install -y libzbar0   # Ubuntu/Debian
```

---

### 7. Lancer le nœud (GUI, Software et Headless)

#### Options de ligne de commande

| Option | Défaut | Description |
| :--- | :--- | :--- |
| `--db` | `poaia_blockchain.db` | Chemin de la base de données SQLite. |
| `--host` | `127.0.0.1` | Adresse d'écoute TCP P2P. |
| `--port` | `18333` | Port d'écoute TCP P2P. |
| `--block-time` | `5` | Temps cible par bloc en secondes (`1–300`). |
| `--threads` | `1` | Nombre de threads CPU de minage (`1–4`). |
| `--peer` | *(aucun)* | Pair de démarrage `host:port` (répétable). |
| `--renderer` | `auto` | Moteur Qt6 : `auto`, `software`, `xcb`, `wayland`, `offscreen`. |
| `--headless` | `false` | Exécute le nœud en ligne de commande pure (sans GUI). |

#### Exemples

```bash
# Interface graphique légère PyQt6 (2 threads CPU, blocs de 5s)
source .venv/bin/activate
python3 main_gui.py --db poaia_v2_node1.db --port 18333 --block-time 5 --threads 2

# Forcer le rendu logiciel XCB pur
python3 main_gui.py --db poaia_v2_node1.db --port 18333 --renderer software

# Nœud de minage sans interface graphique (SSH / serveur)
python3 main_gui.py --db poaia_v2_node1.db --port 18333 --headless

# Activer l'oracle Gemini en direct via variable d'environnement
export GEMINI_API_KEY="votre_cle_api_ici"
python3 main_gui.py --db poaia_v2_node1.db --port 18333 --threads 2
```

---

### 8. Test réseau P2P multi-nœuds

Ouvrez deux terminaux dans le dossier du projet :

**Terminal 1 (Nœud source) :**

```bash
source .venv/bin/activate
python3 main_gui.py --db poaia_v2_node1.db --port 18333 --block-time 5 --threads 2
```

**Terminal 2 (Nœud pair) :**

```bash
source .venv/bin/activate
python3 main_gui.py --db poaia_v2_node2.db --port 18334 --peer 127.0.0.1:18333 --block-time 5 --threads 1
```

Cliquez sur **START AI ALGORITHM** dans les deux fenêtres. Les nœuds vérifient leur Genesis `#0`, synchronisent la chaîne par paquets TCP et entrent en compétition sur la Preuve de Travail double-SHA256.

---

### 9. Guide de l'interface graphique

1. **Panneau Portefeuille** : Adresse Base58Check active, bouton copier, solde confirmé, difficulté, hashrate (`H/s`), hauteur, offre totale & UTXOs, pairs connectés, QR code natif, **Send Token (TX)** et **Scan / Paste QR**.
2. **Barre API & Moteur** : Clé API Gemini optionnelle, sélection du modèle IA (ou `local-heuristic-only`), bouton **Load Key** et **START AI ALGORITHM** / **STOP ALGORITHM**.
3. **Onglet Live Terminal** : Justification IA en temps réel et journaux colorés (export `.json`, `.csv`, `.log`).
4. **Onglet Blockchain Explorer** : Liste des blocs récents (double-clic pour inspecter l'en-tête complet, les transactions et la preuve `.mccos`) + bouton **Verify TX SPV Proof**.
5. **Onglet Wallets & Mempool** : Création d'adresses `secp256k1` (chiffrement optionnel), changement de portefeuille actif, **Export WIF**, **Import WIF** et suivi du mempool.
6. **Onglet P2P & AI Telemetry** : Connexion manuelle à des pairs, réglage dynamique du temps de bloc et des threads CPU, audit intégral de la chaîne, **graphique QPainter** BTC vs PoAIA et télémétrie par bloc.

---

### 10. Preuves `.mccos` et schéma de base de données

Chaque nœud enregistre ses preuves isolées dans `mccos_stamps/<db_stem>/PoAIA_B<height>_<timestamp>_<hash8>.mccos`. Chaque fichier inclut le hash du bloc (hex + préfixe binaire 32 bits), la racine de Merkle, `nBits`, la cible hex 256 bits, le nonce, la difficulté BTC, le multiplicateur IA, le modèle, la chance en bps, le temps de résolution et le nombre de tentatives.

La base SQLite fonctionne en **mode WAL** (`PRAGMA journal_mode=WAL;`) avec clés étrangères activées et contient les tables `blocks`, `transactions`, `utxos`, `wallets`, `mempool`, `ai_difficulty_log` et `peers`.

---

### 11. Dépannage

* **`Could not find the Qt platform plugin "xcb"`** : Installez `libxcb-cursor0` et les bibliothèques XCB listées à la section 6, puis lancez depuis `.venv`.
* **Erreur de segmentation au démarrage** : Souvent liée à un mélange entre `python3-pyqt5` (système) et `PyQt6` (`pip`). Recréez `.venv` proprement et vérifiez `QT_PLUGIN_PATH`.
* **Exécution sans écran (SSH / Docker)** : Utilisez `--renderer offscreen` ou `--headless`.
* **Incompatibilité de Genesis après mise à niveau depuis v1** : La v2.0 utilise `PROTOCOL_VERSION = 2` avec MTP-11. Utilisez un nouveau fichier de base de données (ex. `--db poaia_v2_node1.db`).

---

### 12. Sécurité et avertissement

PoAIA v2.0 est un **projet blockchain expérimental et pédagogique**. Ne l'utilisez pas pour stocker de la valeur réelle. Gardez vos **clés privées WIF** strictement secrètes : toute personne possédant une clé WIF peut dépenser l'intégralité des fonds de l'adresse correspondante.
