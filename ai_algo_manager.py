# ai_algo_manager.py
"""
Manages blockchain state, SQLite database, secp256k1 wallets + WIF backup/import,
signed UTXO transactions, SPV Merkle proofs, google-genai v3.12+ async oracle,
TCP P2P lifecycle, and bounded thread-safe logging.
"""

import asyncio
import csv
import json
import os
import random
import re
import threading
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from ai_algo_engine import AIAlgoEngine
from blockchain_core import (
    AI_MULTIPLIER_MAX,
    AI_MULTIPLIER_MIN,
    DUST_LIMIT_SATS,
    MIN_TX_FEE_SATS,
    REWARD_SYMBOL,
    Block,
    DifficultyController,
    Transaction,
    TxInput,
    TxOutput,
    aia_to_sats,
    sats_to_aia,
)
from blockchain_db import BlockchainDB
from p2p_network import P2PNode
from wallet_crypto import (
    compute_merkle_proof,
    export_private_key_wif,
    generate_keypair,
    import_private_key_wif,
    is_valid_address,
    sign_digest_hex,
    verify_merkle_proof,
)

try:
    from google import genai
    from google.genai import types as genai_types
    HAS_GENAI = True
except ImportError:
    genai = None
    genai_types = None
    HAS_GENAI = False


# Active stable/current Gemini endpoints as of late 2026 (gemini-2.5-flash is retired)
SUPPORTED_MODELS = [
    "gemini-3.5-flash-lite",
    "gemini-3.8-flash",
    "gemini-4-hydrogen",
    "gemini-4-neon",
    "local-heuristic-only",
]

MAX_LOG_ENTRIES = 5000


class AIAlgoManager:
    BLOCK_REWARD = 5.0
    REWARD_SYMBOL = REWARD_SYMBOL
    BLOCK_TIME_SECONDS = 5
    LUCK_FACTOR_MAX = 0.15

    def __init__(
        self,
        log_terminal=None,
        db_path: str = "poaia_blockchain.db",
        listen_host: str = "127.0.0.1",
        listen_port: int = 18333,
        block_time_sec: int = 5,
        miner_threads: int = 1,
        bootstrap_peers: Optional[List[str]] = None,
    ):
        self.log_terminal = log_terminal
        self.log_signal = None
        self.api_key = os.environ.get("GEMINI_API_KEY", "").strip()
        self.selected_model = SUPPORTED_MODELS[0]
        self.gemini_client = None
        self.log_entries: List[Dict[str, str]] = []
        self.is_running = False
        self.BLOCK_TIME_SECONDS = max(1, int(block_time_sec))
        self.bootstrap_peers = list(bootstrap_peers or [])
        self.active_loop: Optional[asyncio.AbstractEventLoop] = None
        self.last_ai_rationale = "Waiting for first PoAIA block cycle."

        self.db = BlockchainDB(db_path=db_path)

        active = self.db.get_active_wallet()
        if not active:
            addr, pub_hex, priv_pem, is_enc = generate_keypair()
            self.db.save_wallet(addr, "Primary Node Wallet", pub_hex, priv_pem, is_enc, set_active=True)
            active = self.db.get_active_wallet()

        self.node_id = f"PoAIANode-{random.randint(10000, 99999)}"
        self.wallet_address = active["address"]
        self.wallet_pubkey_hex = active["pubkey_hex"]
        self.peer_count = 0

        self.block_height = 0
        self.balance = 0.0
        self.current_difficulty = 1.0
        self.last_block_hash = "0" * 64
        self.refresh_state_from_db()

        self.p2p = P2PNode(self, host=listen_host, port=listen_port)
        self.engine = AIAlgoEngine(self, miner_threads=miner_threads)

        if self.api_key and HAS_GENAI:
            self._init_gemini_client(self.api_key)

        self.log_message(f"Node ID: {self.node_id} | DB: {db_path} | Tip Height: #{self.block_height}")
        self.log_message(f"Active secp256k1 Address: {self.wallet_address}", color="gold")

    def refresh_state_from_db(self):
        tip = self.db.get_chain_tip()
        if tip:
            self.block_height = int(tip["height"])
            self.current_difficulty = float(tip["difficulty"])
            self.last_block_hash = str(tip["block_hash"])
        self.balance = sats_to_aia(self.db.get_balance_sats(self.wallet_address))

    # --- Gemini API Oracle ---

    def _init_gemini_client(self, key: str) -> bool:
        if not HAS_GENAI:
            self.log_message("google-genai not installed — running Local Heuristic mode.", color="gold")
            self.gemini_client = None
            return False
        try:
            self.gemini_client = genai.Client(api_key=key)
            return True
        except Exception as e:
            self.gemini_client = None
            self.log_message(f"Gemini client init failed: {e}", color="red")
            return False

    def set_api_key(self, key: str, model_id: Optional[str] = None) -> bool:
        if model_id:
            self.selected_model = model_id
        if self.selected_model == "local-heuristic-only":
            self.api_key = key.strip()
            self.gemini_client = None
            self.log_message("AI Mode: Local Deterministic Heuristic (100% offline PoAIA).", color="teal")
            return True
        if not key.strip():
            self.gemini_client = None
            self.log_message("No API Key set — using Local Deterministic Heuristic fallback.", color="gold")
            return True
        self.api_key = key.strip()
        if self._init_gemini_client(self.api_key):
            self.log_message(f"Gemini API Key loaded. Active model: {self.selected_model}", color="teal")
        return True

    async def solve_block_encryption(
        self,
        btc_difficulty: float,
        height: int,
        prev_hash: str,
        mempool_count: int,
    ) -> Tuple[str, float, str, str, str]:
        recent_times = self.db.get_recent_solve_times(limit=6)
        avg_solve = (sum(recent_times) / len(recent_times)) if recent_times else 0.0

        if self.gemini_client is not None and self.selected_model != "local-heuristic-only":
            prompt = (
                "You are the Proof-of-A.I.-Algorithm (PoAIA) v2 consensus oracle for a Bitcoin-style blockchain.\n"
                f"Block Height: {height}\n"
                f"Previous Block Hash: {prev_hash}\n"
                f"BTC Smoothed Base Difficulty: {btc_difficulty:.4f}\n"
                f"Recent Avg Solve Time (s): {avg_solve:.2f}\n"
                f"Target Block Time (s): {self.BLOCK_TIME_SECONDS}\n"
                f"Mempool TX Count: {mempool_count}\n\n"
                "Respond ONLY with valid compact JSON (no markdown fences) containing:\n"
                '{"ai_multiplier": <float strictly in [0.75, 1.35]>, '
                '"proof_signature": "<short derivation referencing the prev hash>", '
                '"reason": "<concise 1-sentence retarget rationale>"}'
            )
            try:
                config = genai_types.GenerateContentConfig(temperature=0.30, max_output_tokens=220)
                resp = await asyncio.wait_for(
                    self.gemini_client.aio.models.generate_content(
                        model=self.selected_model,
                        contents=prompt,
                        config=config,
                    ),
                    timeout=18.0,
                )
                raw_text = (resp.text or "").strip()
                cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_text, flags=re.IGNORECASE | re.DOTALL).strip()
                parsed = json.loads(cleaned)
                mult = max(AI_MULTIPLIER_MIN, min(AI_MULTIPLIER_MAX, float(parsed["ai_multiplier"])))
                sig = str(parsed.get("proof_signature", "")).strip() or f"PoAIA-{prev_hash[:12]}-{height}"
                reason = str(parsed.get("reason", "Gemini telemetry retarget")).strip()
                proof_text = f"[{self.selected_model}] H={height}|Prev={prev_hash[:16]}|Mult={mult:.4f}|Proof={sig}|Reason={reason}"
                self.last_ai_rationale = f"[{self.selected_model}] x{mult:.4f} — {reason}"
                self.log_message(f"Gemini AI Proof ({self.selected_model}): x{mult:.4f} — {reason}", color="teal")
                return proof_text, mult, self.selected_model, "gemini-live", reason
            except Exception as e:
                self.log_message(f"Gemini fallback triggered ({type(e).__name__}: {e})", color="gold")

        mult, reason = DifficultyController.deterministic_ai_heuristic(
            prev_hash, recent_times, mempool_count, target_block_time=self.BLOCK_TIME_SECONDS
        )
        proof_text = f"[local-heuristic] H={height}|Prev={prev_hash[:16]}|Mult={mult:.4f}|TXs={mempool_count}|{reason}"
        self.last_ai_rationale = f"[local-heuristic] x{mult:.4f} — {reason}"
        return proof_text, mult, "local-heuristic", "local-fallback", reason

    # --- Consensus Commit & P2P Handlers ---

    def distribute_reward(
        self,
        mined_block: Block,
        btc_diff: float,
        solve_time: float,
        attempts: int,
        ai_summary: str,
    ) -> Tuple[bool, str]:
        ok, msg = self.db.commit_validated_block(
            mined_block, btc_diff=btc_diff, solve_time=solve_time, attempts=attempts, ai_summary=ai_summary
        )
        if not ok:
            return False, msg

        self.refresh_state_from_db()
        reward_sats = sum(o.amount_sats for o in mined_block.transactions[0].outputs)
        self.log_message(
            f"*** BLOCK MINTED: #{mined_block.header.height} ***\n"
            f"    Hash: {mined_block.block_hash}\n"
            f"    Merkle: {mined_block.header.merkle_root[:24]}... | Nonce: {mined_block.header.nonce:,}\n"
            f"    Reward: {sats_to_aia(reward_sats):.4f} {self.REWARD_SYMBOL} → {mined_block.header.miner_address}\n"
            f"    Balance: {self.balance:.4f} {self.REWARD_SYMBOL} | .mccos: {mined_block.mccos_ref}",
            color="teal",
        )
        return True, msg

    def handle_peer_block(self, blk: Block, source_endpoint: str) -> Tuple[bool, str]:
        ok, msg = self.db.commit_validated_block(blk, ai_summary=f"Peer {source_endpoint}")
        if ok:
            self.refresh_state_from_db()
            self.engine.notify_peer_block_won()
            self.log_message(
                f"PEER BLOCK ACCEPTED (#{blk.header.height}) from {source_endpoint}: {blk.block_hash[:16]}...",
                color="teal",
            )
        return ok, msg

    def handle_peer_chain(self, blocks: List[Block], source_endpoint: str) -> Tuple[bool, str]:
        ok, msg = self.db.replace_chain_if_heavier(blocks)
        if ok:
            self.refresh_state_from_db()
            self.engine.notify_peer_block_won()
        return ok, msg

    # --- Wallets, WIF Import/Export & Signed UTXO Transactions ---

    def create_new_wallet(self, label: str, passphrase: Optional[str] = None, set_active: bool = True) -> str:
        addr, pub_hex, priv_pem, is_enc = generate_keypair(passphrase=passphrase or None)
        self.db.save_wallet(addr, label.strip() or "Wallet", pub_hex, priv_pem, is_enc, set_active=set_active)
        if set_active:
            self.wallet_address = addr
            self.wallet_pubkey_hex = pub_hex
            self.refresh_state_from_db()
        self.log_message(f"Created secp256k1 wallet '{label}': {addr} (encrypted={is_enc})", color="gold")
        return addr

    def export_wallet_wif(self, address: str, passphrase: Optional[str] = None) -> Tuple[bool, str]:
        w = self.db.get_wallet_by_address(address)
        if not w:
            return False, "Wallet not found."
        try:
            wif = export_private_key_wif(w["privkey_pem"], passphrase=passphrase or None)
            return True, wif
        except Exception as e:
            return False, f"WIF export failed (check passphrase): {e}"

    def import_wallet_from_wif(self, wif: str, label: str, passphrase: Optional[str] = None) -> Tuple[bool, str]:
        try:
            addr, pub_hex, priv_pem, is_enc = import_private_key_wif(wif, passphrase=passphrase or None)
            self.db.save_wallet(addr, label.strip() or "Imported WIF", pub_hex, priv_pem, is_enc, set_active=True)
            self.wallet_address = addr
            self.wallet_pubkey_hex = pub_hex
            self.refresh_state_from_db()
            self.log_message(f"Imported WIF wallet '{label}': {addr}", color="gold")
            return True, addr
        except Exception as e:
            return False, f"WIF import failed: {e}"

    def switch_wallet(self, address: str) -> bool:
        if self.db.set_active_wallet(address):
            w = self.db.get_active_wallet()
            self.wallet_address = w["address"]
            self.wallet_pubkey_hex = w["pubkey_hex"]
            self.refresh_state_from_db()
            self.log_message(f"Switched active wallet to: {address}", color="gold")
            return True
        return False

    def create_and_send_transaction(
        self,
        recipient_address: str,
        amount_aia: float,
        fee_aia: float = sats_to_aia(MIN_TX_FEE_SATS),
        passphrase: Optional[str] = None,
    ) -> Tuple[bool, str]:
        recipient_address = recipient_address.strip()
        if not is_valid_address(recipient_address):
            return False, "Invalid recipient Base58Check address."

        amount_sats = aia_to_sats(amount_aia)
        fee_sats = max(MIN_TX_FEE_SATS, aia_to_sats(fee_aia))
        if amount_sats < DUST_LIMIT_SATS:
            return False, f"Amount below dust limit ({DUST_LIMIT_SATS} sats)."

        wallet = self.db.get_active_wallet()
        if not wallet:
            return False, "No active wallet found."

        utxos = self.db.get_spendable_utxos(wallet["address"], exclude_mempool_spends=True)
        selected = []
        total_in = 0
        needed = amount_sats + fee_sats
        for u in utxos:
            selected.append(u)
            total_in += int(u["amount_sats"])
            if total_in >= needed:
                break

        if total_in < needed:
            return False, (
                f"Insufficient spendable balance.\n"
                f"Available: {sats_to_aia(total_in):.8f} %AIA%\n"
                f"Required:  {sats_to_aia(needed):.8f} %AIA%"
            )

        outputs = [TxOutput(address=recipient_address, amount_sats=amount_sats)]
        change = total_in - needed
        if change >= DUST_LIMIT_SATS:
            outputs.append(TxOutput(address=wallet["address"], amount_sats=change))
        else:
            fee_sats += change  # Absorb sub-dust remainder into miner fee
            change = 0

        inputs = [TxInput(prev_txid=u["txid"], prev_vout=int(u["vout"])) for u in selected]
        tx = Transaction(inputs=inputs, outputs=outputs)
        digest = tx.signing_digest()

        try:
            for inp in tx.inputs:
                inp.script_sig = sign_digest_hex(wallet["privkey_pem"], digest, passphrase=passphrase or None)
                inp.pubkey_hex = wallet["pubkey_hex"]
        except Exception as e:
            return False, f"Signing failed (check wallet passphrase): {e}"

        tx.finalize()
        ok, msg = self.db.add_mempool_tx(tx)
        if not ok:
            return False, f"Mempool rejected TX: {msg}"

        self.refresh_state_from_db()
        self.log_message(
            f"SIGNED TX BROADCAST: {tx.txid[:16]}... | {amount_aia:.4f} %AIA% → {recipient_address[:16]}... | "
            f"Fee: {sats_to_aia(fee_sats):.6f} | Change: {sats_to_aia(change):.4f}",
            color="gold",
        )
        if self.active_loop and self.active_loop.is_running() and self.p2p.running:
            asyncio.run_coroutine_threadsafe(self.p2p.broadcast_tx(tx), self.active_loop)

        return True, f"Transaction signed & queued in mempool!\nTXID: {tx.txid}"

    # --- SPV Merkle Inclusion Proof Verification ---

    def verify_tx_spv(self, txid: str) -> Tuple[bool, str]:
        txid = txid.strip()
        loc = self.db.get_tx_location(txid)
        if not loc:
            return False, f"TXID not confirmed in blockchain: {txid}"
        blk_row = self.db.get_block_by_height(int(loc["block_height"]))
        if not blk_row:
            return False, "Referenced block not found."
        blk = Block.from_dict(json.loads(blk_row["raw_block_json"]))
        txids = [t.txid for t in blk.transactions]
        proof = compute_merkle_proof(txids, txid)
        valid = verify_merkle_proof(txid, blk.header.merkle_root, proof)
        return valid, (
            f"SPV Merkle Proof {'VALID' if valid else 'INVALID'}\n"
            f"Block Height: #{blk.header.height}\n"
            f"Merkle Root:  {blk.header.merkle_root}\n"
            f"Proof Steps:  {len(proof)}\n"
            f"Path JSON:\n{json.dumps(proof, indent=2)}"
        )

    # --- Logging & Exports ---

    def log_message(self, message: str, color: str = "teal"):
        if self.log_signal is not None and threading.current_thread() is not threading.main_thread():
            self.log_signal.emit(message, color)
            return

        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.log_entries.append({"timestamp": timestamp, "message": message, "color": color})
        if len(self.log_entries) > MAX_LOG_ENTRIES:
            self.log_entries = self.log_entries[-MAX_LOG_ENTRIES:]

        if self.log_terminal is not None:
            html_color = {"teal": "#00FFCC", "red": "#FF5566", "gold": "#FFD700"}.get(color, "#00FFCC")
            safe_msg = (
                message.replace("&", "&amp;")
                .replace("<", "&lt;")
                .replace(">", "&gt;")
                .replace("\n", "<br>")
            )
            self.log_terminal.insertHtml(f'<span style="color: {html_color};">[{timestamp}] {safe_msg}</span><br>')
            self.log_terminal.ensureCursorVisible()

    def save_log(self, file_name: str, file_format: str):
        if file_format == "json":
            with open(file_name, "w", encoding="utf-8") as f:
                json.dump(self.log_entries, f, indent=2)
        elif file_format == "csv":
            with open(file_name, "w", newline="", encoding="utf-8") as f:
                writer = csv.writer(f)
                writer.writerow(["Timestamp", "Color", "Message"])
                for e in self.log_entries:
                    writer.writerow([e["timestamp"], e["color"], e["message"]])
        else:
            with open(file_name, "w", encoding="utf-8") as f:
                for e in self.log_entries:
                    f.write(f"[{e['timestamp']}] {e['message']}\n")
        self.log_message(f"Log exported ({file_format.upper()}): {file_name}", color="gold")

    def export_chain_json(self, file_name: str):
        blocks = [b.to_dict() for b in self.db.get_blocks_range(0, limit=1_000_000)]
        with open(file_name, "w", encoding="utf-8") as f:
            json.dump({"network": "PoAIA-v2", "height": len(blocks) - 1, "blocks": blocks}, f, indent=2)
        self.log_message(f"Exported {len(blocks)} blockchain blocks to {file_name}", color="gold")

    def shutdown(self):
        self.engine.shutdown_executor()
        self.db.close()

