# blockchain_db.py
"""
Thread-safe persistent SQLite WAL Blockchain, UTXO, Wallet, Mempool, Peer & AI Telemetry DB.
Upgrades:
- Python 3.14 clean timezone-aware UTC timestamps (no utcnow/utcfromtimestamp warnings)
- Per-node isolated .mccos proof directories (`mccos_stamps/<db_stem>/`)
- MTP-11 timestamp enforcement during block commit, full chain audit & P2P reorgs
- Exact 256-bit target hex telemetry + chronological difficulty chart series queries
"""

import json
import os
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from blockchain_core import (
    GENESIS_BLOCK,
    MTP_WINDOW,
    Block,
    Transaction,
    bits_to_target,
    block_work_from_bits,
    sats_to_aia,
    verify_block,
    verify_transaction,
)


def _utc_now_str() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _utc_from_ts(ts: int, fmt: str) -> str:
    return datetime.fromtimestamp(int(ts), tz=timezone.utc).strftime(fmt)


class BlockchainDB:
    def __init__(self, db_path: str = "poaia_blockchain.db", mccos_dir: str = "mccos_stamps"):
        self.db_path = db_path
        db_stem = Path(db_path).stem or "default_node"
        self.mccos_dir = os.path.join(mccos_dir, db_stem)
        os.makedirs(self.mccos_dir, exist_ok=True)
        self.lock = threading.RLock()
        self.conn = sqlite3.connect(self.db_path, check_same_thread=False, timeout=30.0)
        self.conn.row_factory = sqlite3.Row
        self._configure_and_migrate()
        self._ensure_genesis()

    def _configure_and_migrate(self):
        with self.lock:
            cur = self.conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL;")
            cur.execute("PRAGMA foreign_keys=ON;")
            cur.execute("PRAGMA synchronous=NORMAL;")
            cur.execute("PRAGMA cache_size=-16000;")
            cur.execute("PRAGMA temp_store=MEMORY;")

            cur.executescript(
                """
                CREATE TABLE IF NOT EXISTS blocks (
                    height INTEGER PRIMARY KEY,
                    block_hash TEXT UNIQUE NOT NULL,
                    prev_block_hash TEXT NOT NULL,
                    merkle_root TEXT NOT NULL,
                    timestamp INTEGER NOT NULL,
                    version INTEGER NOT NULL,
                    bits INTEGER NOT NULL,
                    nonce INTEGER NOT NULL,
                    difficulty REAL NOT NULL,
                    ai_difficulty_factor REAL NOT NULL,
                    ai_swirl_source TEXT NOT NULL,
                    ai_model_id TEXT NOT NULL,
                    ai_proof_hash TEXT NOT NULL,
                    ai_proof_text TEXT NOT NULL,
                    luck_bps INTEGER NOT NULL,
                    reward_sats INTEGER NOT NULL,
                    fees_sats INTEGER NOT NULL,
                    miner_address TEXT NOT NULL,
                    tx_count INTEGER NOT NULL,
                    mccos_ref TEXT NOT NULL,
                    raw_block_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_blocks_miner ON blocks(miner_address);
                CREATE INDEX IF NOT EXISTS idx_blocks_ts ON blocks(timestamp);

                CREATE TABLE IF NOT EXISTS transactions (
                    txid TEXT PRIMARY KEY,
                    block_height INTEGER NOT NULL,
                    tx_index INTEGER NOT NULL,
                    is_coinbase INTEGER NOT NULL,
                    timestamp INTEGER NOT NULL,
                    fee_sats INTEGER NOT NULL,
                    total_output_sats INTEGER NOT NULL,
                    raw_tx_json TEXT NOT NULL,
                    FOREIGN KEY (block_height) REFERENCES blocks(height) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_txs_height ON transactions(block_height);

                CREATE TABLE IF NOT EXISTS utxos (
                    txid TEXT NOT NULL,
                    vout INTEGER NOT NULL,
                    address TEXT NOT NULL,
                    amount_sats INTEGER NOT NULL,
                    block_height INTEGER NOT NULL,
                    is_coinbase INTEGER NOT NULL,
                    spent INTEGER NOT NULL DEFAULT 0,
                    spent_by_txid TEXT,
                    PRIMARY KEY (txid, vout)
                );
                CREATE INDEX IF NOT EXISTS idx_utxos_addr_spent ON utxos(address, spent);

                CREATE TABLE IF NOT EXISTS wallets (
                    address TEXT PRIMARY KEY,
                    label TEXT NOT NULL,
                    pubkey_hex TEXT NOT NULL,
                    privkey_pem TEXT NOT NULL,
                    is_encrypted INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    is_active INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS mempool (
                    txid TEXT PRIMARY KEY,
                    raw_tx_json TEXT NOT NULL,
                    fee_sats INTEGER NOT NULL,
                    received_at INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS ai_difficulty_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    block_height INTEGER NOT NULL,
                    btc_difficulty REAL NOT NULL,
                    ai_multiplier REAL NOT NULL,
                    final_difficulty REAL NOT NULL,
                    target_hex TEXT NOT NULL,
                    solve_time_sec REAL NOT NULL,
                    nonce_attempts INTEGER NOT NULL,
                    hashrate_hps REAL NOT NULL,
                    ai_model TEXT NOT NULL,
                    ai_summary TEXT NOT NULL,
                    timestamp TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS peers (
                    endpoint TEXT PRIMARY KEY,
                    last_seen INTEGER NOT NULL,
                    best_height INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'known'
                );
                """
            )
            self.conn.commit()

    def _ensure_genesis(self):
        with self.lock:
            row = self.conn.execute("SELECT height FROM blocks WHERE height = 0").fetchone()
            if row is None:
                stamp = self.write_mccos_stamp(
                    GENESIS_BLOCK, btc_diff=1.0, solve_time=0.0, attempts=GENESIS_BLOCK.header.nonce + 1
                )
                GENESIS_BLOCK.mccos_ref = stamp
                self._insert_block_internal(
                    GENESIS_BLOCK,
                    fees_sats=0,
                    ai_metrics={
                        "btc_difficulty": 1.0,
                        "ai_multiplier": 1.0,
                        "solve_time_sec": 0.0,
                        "nonce_attempts": GENESIS_BLOCK.header.nonce + 1,
                        "hashrate_hps": 0.0,
                        "ai_model": "genesis-protocol-v2",
                        "ai_summary": "Deterministic Genesis Block #0",
                    },
                )
                self.conn.commit()

    def write_mccos_stamp(self, block: Block, btc_diff: float, solve_time: float, attempts: int) -> str:
        """Creates an isolated per-node .mccos cryptographic measurement proof stamp."""
        h = block.header
        ts_str = _utc_from_ts(h.timestamp, "%Y%m%d_%H%M%S")
        fname = f"PoAIA_B{h.height}_{ts_str}_{block.block_hash[:8]}.mccos"
        fpath = os.path.join(self.mccos_dir, fname)
        binary_prefix = bin(int(block.block_hash, 16))[2:].zfill(256)[:32]
        payload = {
            "protocol": "PoAIA-MCCOS-v2",
            "block_height": h.height,
            "block_hash_hex": block.block_hash,
            "block_hash_bin_prefix32": binary_prefix,
            "prev_block_hash": h.prev_block_hash,
            "merkle_root": h.merkle_root,
            "timestamp_utc": _utc_from_ts(h.timestamp, "%Y-%m-%d %H:%M:%S UTC"),
            "bits_hex": hex(h.bits),
            "target_hex": f"0x{bits_to_target(h.bits):064x}",
            "nonce": h.nonce,
            "btc_base_difficulty": round(btc_diff, 6),
            "ai_difficulty_factor": h.ai_difficulty_factor,
            "final_difficulty": round(h.difficulty, 6),
            "ai_model_id": h.ai_model_id,
            "ai_swirl_source": block.ai_swirl_source,
            "ai_proof_hash": h.ai_proof_hash,
            "ai_proof_excerpt": block.ai_proof_text[:320],
            "luck_bps": h.luck_bps,
            "miner_address": h.miner_address,
            "tx_count": len(block.transactions),
            "solve_time_sec": round(solve_time, 4),
            "nonce_attempts": attempts,
            "plain_text_ref": f"Block {h.height} mined by {h.miner_address} | Nonce {h.nonce}",
        }
        with open(fpath, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2)
        return fname

    def _insert_block_internal(self, block: Block, fees_sats: int, ai_metrics: Optional[Dict[str, Any]] = None):
        h = block.header
        reward_sats = sum(o.amount_sats for o in block.transactions[0].outputs)
        self.conn.execute(
            """
            INSERT INTO blocks (
                height, block_hash, prev_block_hash, merkle_root, timestamp, version, bits, nonce,
                difficulty, ai_difficulty_factor, ai_swirl_source, ai_model_id, ai_proof_hash,
                ai_proof_text, luck_bps, reward_sats, fees_sats, miner_address, tx_count,
                mccos_ref, raw_block_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                h.height,
                block.block_hash,
                h.prev_block_hash,
                h.merkle_root,
                h.timestamp,
                h.version,
                h.bits,
                h.nonce,
                h.difficulty,
                h.ai_difficulty_factor,
                block.ai_swirl_source,
                h.ai_model_id,
                h.ai_proof_hash,
                block.ai_proof_text,
                h.luck_bps,
                reward_sats,
                fees_sats,
                h.miner_address,
                len(block.transactions),
                block.mccos_ref,
                json.dumps(block.to_dict()),
            ),
        )

        for idx, tx in enumerate(block.transactions):
            tx_fee = 0
            if not tx.is_coinbase:
                total_in = 0
                for inp in tx.inputs:
                    row = self.conn.execute(
                        "SELECT amount_sats FROM utxos WHERE txid = ? AND vout = ?",
                        (inp.prev_txid, inp.prev_vout),
                    ).fetchone()
                    if row is not None:
                        total_in += int(row["amount_sats"])
                    self.conn.execute(
                        "UPDATE utxos SET spent = 1, spent_by_txid = ? WHERE txid = ? AND vout = ?",
                        (tx.txid, inp.prev_txid, inp.prev_vout),
                    )
                total_out = sum(o.amount_sats for o in tx.outputs)
                tx_fee = max(0, total_in - total_out)

            total_out = sum(o.amount_sats for o in tx.outputs)
            self.conn.execute(
                """
                INSERT INTO transactions (
                    txid, block_height, tx_index, is_coinbase, timestamp,
                    fee_sats, total_output_sats, raw_tx_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    tx.txid,
                    h.height,
                    idx,
                    1 if tx.is_coinbase else 0,
                    h.timestamp,
                    tx_fee,
                    total_out,
                    json.dumps(tx.to_dict()),
                ),
            )

            for vout, out in enumerate(tx.outputs):
                self.conn.execute(
                    """
                    INSERT INTO utxos (txid, vout, address, amount_sats, block_height, is_coinbase, spent)
                    VALUES (?, ?, ?, ?, ?, ?, 0)
                    """,
                    (tx.txid, vout, out.address, out.amount_sats, h.height, 1 if tx.is_coinbase else 0),
                )

            self.conn.execute("DELETE FROM mempool WHERE txid = ?", (tx.txid,))

        if ai_metrics:
            target_hex = f"0x{bits_to_target(h.bits):064x}"[:22] + "..."
            self.conn.execute(
                """
                INSERT INTO ai_difficulty_log (
                    block_height, btc_difficulty, ai_multiplier, final_difficulty, target_hex,
                    solve_time_sec, nonce_attempts, hashrate_hps, ai_model, ai_summary, timestamp
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    h.height,
                    float(ai_metrics.get("btc_difficulty", h.difficulty)),
                    float(ai_metrics.get("ai_multiplier", h.ai_difficulty_factor)),
                    float(h.difficulty),
                    target_hex,
                    float(ai_metrics.get("solve_time_sec", 0.0)),
                    int(ai_metrics.get("nonce_attempts", 0)),
                    float(ai_metrics.get("hashrate_hps", 0.0)),
                    str(ai_metrics.get("ai_model", h.ai_model_id)),
                    str(ai_metrics.get("ai_summary", ""))[:300],
                    _utc_now_str(),
                ),
            )

    def commit_validated_block(
        self,
        block: Block,
        btc_diff: Optional[float] = None,
        solve_time: float = 0.0,
        attempts: int = 0,
        ai_summary: str = "",
    ) -> Tuple[bool, str]:
        with self.lock:
            tip = self.get_chain_tip()
            expected_height = (tip["height"] + 1) if tip else 0
            expected_prev = tip["block_hash"] if tip else ("0" * 64)
            prev_ts = self.get_recent_timestamps(MTP_WINDOW)

            ok, reason, fees_sats = verify_block(
                block, expected_height, expected_prev, self.lookup_utxo, prev_timestamps=prev_ts
            )
            if not ok:
                return False, reason

            if not block.mccos_ref:
                block.mccos_ref = self.write_mccos_stamp(
                    block,
                    btc_diff=btc_diff if btc_diff is not None else block.header.difficulty,
                    solve_time=solve_time,
                    attempts=attempts,
                )

            hashrate = (attempts / solve_time) if solve_time > 0 else 0.0
            metrics = {
                "btc_difficulty": btc_diff if btc_diff is not None else block.header.difficulty,
                "ai_multiplier": block.header.ai_difficulty_factor,
                "solve_time_sec": solve_time,
                "nonce_attempts": attempts,
                "hashrate_hps": hashrate,
                "ai_model": block.header.ai_model_id,
                "ai_summary": ai_summary or block.ai_swirl_source,
            }
            try:
                self.conn.execute("BEGIN IMMEDIATE")
                self._insert_block_internal(block, fees_sats=fees_sats, ai_metrics=metrics)
                self.conn.commit()
                return True, f"Block #{block.header.height} committed ({block.block_hash[:14]}...)"
            except Exception as e:
                self.conn.rollback()
                return False, f"SQLite commit failed: {e}"

    def replace_chain_if_heavier(self, candidate_blocks: List[Block]) -> Tuple[bool, str]:
        with self.lock:
            if not candidate_blocks:
                return False, "Empty candidate chain"
            if candidate_blocks[0].block_hash != GENESIS_BLOCK.block_hash:
                return False, "Candidate chain genesis mismatch"

            current_work = self.get_cumulative_work()
            cand_work = sum(block_work_from_bits(b.header.bits) for b in candidate_blocks)
            if cand_work <= current_work:
                return False, "Candidate chain does not have greater cumulative work"

            mem_utxos: Dict[Tuple[str, int], Tuple[str, int, bool]] = {}

            def mem_lookup(txid: str, vout: int):
                return mem_utxos.get((txid, vout))

            prev_hash = "0" * 64
            prev_ts_list: List[int] = []
            fees_per_height: Dict[int, int] = {}

            for height, blk in enumerate(candidate_blocks):
                if height == 0:
                    if blk.block_hash != GENESIS_BLOCK.block_hash:
                        return False, "Genesis hash mismatch"
                    fees_per_height[0] = 0
                else:
                    ok, msg, fees = verify_block(
                        blk, height, prev_hash, mem_lookup, prev_timestamps=prev_ts_list[-MTP_WINDOW:]
                    )
                    if not ok:
                        return False, f"Candidate block #{height} invalid: {msg}"
                    fees_per_height[height] = fees
                for tx in blk.transactions:
                    if not tx.is_coinbase:
                        for inp in tx.inputs:
                            op = (inp.prev_txid, inp.prev_vout)
                            if op not in mem_utxos:
                                return False, f"Missing UTXO during reorg at #{height}: {op}"
                            addr, amt, _ = mem_utxos[op]
                            mem_utxos[op] = (addr, amt, True)
                    for vout, out in enumerate(tx.outputs):
                        mem_utxos[(tx.txid, vout)] = (out.address, out.amount_sats, False)
                prev_hash = blk.block_hash
                prev_ts_list.append(blk.header.timestamp)

            old_mempool = self.get_mempool_txs()
            try:
                self.conn.execute("BEGIN IMMEDIATE")
                self.conn.execute("DELETE FROM utxos")
                self.conn.execute("DELETE FROM transactions")
                self.conn.execute("DELETE FROM blocks")
                self.conn.execute("DELETE FROM ai_difficulty_log")
                for height, blk in enumerate(candidate_blocks):
                    if not blk.mccos_ref:
                        blk.mccos_ref = self.write_mccos_stamp(blk, blk.header.difficulty, 0.0, 0)
                    self._insert_block_internal(
                        blk,
                        fees_sats=fees_per_height[height],
                        ai_metrics={
                            "btc_difficulty": blk.header.difficulty,
                            "ai_multiplier": blk.header.ai_difficulty_factor,
                            "solve_time_sec": 0.0,
                            "nonce_attempts": 0,
                            "hashrate_hps": 0.0,
                            "ai_model": blk.header.ai_model_id,
                            "ai_summary": "P2P Sync / Reorg",
                        },
                    )
                for tx in old_mempool:
                    ok, fee, _ = verify_transaction(tx, self.lookup_utxo)
                    if ok:
                        self.conn.execute(
                            "INSERT OR IGNORE INTO mempool (txid, raw_tx_json, fee_sats, received_at) VALUES (?, ?, ?, ?)",
                            (tx.txid, json.dumps(tx.to_dict()), fee, int(time.time())),
                        )
                self.conn.commit()
                return True, f"Reorged to heavier peer chain at height #{len(candidate_blocks) - 1}"
            except Exception as e:
                self.conn.rollback()
                return False, f"Reorg failed: {e}"

    def lookup_utxo(self, txid: str, vout: int) -> Optional[Tuple[str, int, bool]]:
        with self.lock:
            row = self.conn.execute(
                "SELECT address, amount_sats, spent FROM utxos WHERE txid = ? AND vout = ?",
                (txid, vout),
            ).fetchone()
            return (str(row["address"]), int(row["amount_sats"]), bool(row["spent"])) if row else None

    def get_chain_tip(self) -> Optional[Dict[str, Any]]:
        with self.lock:
            row = self.conn.execute("SELECT * FROM blocks ORDER BY height DESC LIMIT 1").fetchone()
            return dict(row) if row else None

    def get_cumulative_work(self) -> int:
        with self.lock:
            rows = self.conn.execute("SELECT bits FROM blocks").fetchall()
            return sum(block_work_from_bits(int(r["bits"])) for r in rows)

    def get_recent_headers(self, limit: int = 20) -> List[Tuple[int, int, int]]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT height, timestamp, bits FROM blocks ORDER BY height DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [(int(r["height"]), int(r["timestamp"]), int(r["bits"])) for r in reversed(rows)]

    def get_recent_timestamps(self, limit: int = MTP_WINDOW) -> List[int]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT timestamp FROM blocks ORDER BY height DESC LIMIT ?", (limit,)
            ).fetchall()
            return [int(r["timestamp"]) for r in reversed(rows)]

    def get_recent_solve_times(self, limit: int = 10) -> List[float]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT solve_time_sec FROM ai_difficulty_log WHERE block_height > 0 ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [float(r["solve_time_sec"]) for r in reversed(rows)]

    def get_blocks_range(self, start_height: int = 0, limit: int = 200) -> List[Block]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT raw_block_json FROM blocks WHERE height >= ? ORDER BY height ASC LIMIT ?",
                (start_height, limit),
            ).fetchall()
            return [Block.from_dict(json.loads(r["raw_block_json"])) for r in rows]

    def get_recent_blocks_summary(self, limit: int = 80) -> List[Dict[str, Any]]:
        with self.lock:
            rows = self.conn.execute(
                """
                SELECT height, block_hash, prev_block_hash, nonce, difficulty,
                       ai_difficulty_factor, ai_swirl_source, ai_model_id, ai_proof_hash,
                       reward_sats, fees_sats, luck_bps, miner_address, tx_count,
                       mccos_ref, timestamp
                FROM blocks ORDER BY height DESC LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_block_by_height(self, height: int) -> Optional[Dict[str, Any]]:
        with self.lock:
            row = self.conn.execute("SELECT * FROM blocks WHERE height = ?", (height,)).fetchone()
            return dict(row) if row else None

    def get_tx_location(self, txid: str) -> Optional[Dict[str, Any]]:
        with self.lock:
            row = self.conn.execute(
                "SELECT block_height, tx_index FROM transactions WHERE txid = ?", (txid,)
            ).fetchone()
            return dict(row) if row else None

    def get_ai_telemetry(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT * FROM ai_difficulty_log ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
            return [dict(r) for r in rows]

    def get_difficulty_series(self, limit: int = 60) -> List[Dict[str, Any]]:
        """Chronological series for lightweight QPainter dual-curve chart rendering."""
        with self.lock:
            rows = self.conn.execute(
                """
                SELECT block_height, btc_difficulty, ai_multiplier, final_difficulty, solve_time_sec, hashrate_hps
                FROM ai_difficulty_log ORDER BY id DESC LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [dict(r) for r in reversed(rows)]

    def get_chain_stats(self) -> Dict[str, Any]:
        with self.lock:
            supply_row = self.conn.execute("SELECT COALESCE(SUM(reward_sats), 0) AS minted FROM blocks").fetchone()
            utxo_row = self.conn.execute("SELECT COUNT(*) AS cnt FROM utxos WHERE spent = 0").fetchone()
            tx_row = self.conn.execute("SELECT COUNT(*) AS cnt FROM transactions").fetchone()
            return {
                "total_supply_aia": sats_to_aia(int(supply_row["minted"])),
                "utxo_count": int(utxo_row["cnt"]),
                "tx_count": int(tx_row["cnt"]),
                "work_bits": self.get_cumulative_work().bit_length(),
            }

    # --- Balances & UTXOs ---

    def get_balance_sats(self, address: str, exclude_mempool_spends: bool = True) -> int:
        return sum(u["amount_sats"] for u in self.get_spendable_utxos(address, exclude_mempool_spends))

    def get_spendable_utxos(self, address: str, exclude_mempool_spends: bool = True) -> List[Dict[str, Any]]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT txid, vout, amount_sats, block_height, is_coinbase FROM utxos WHERE address = ? AND spent = 0 ORDER BY block_height ASC",
                (address,),
            ).fetchall()
            utxos = [dict(r) for r in rows]
            if exclude_mempool_spends:
                pending_spends = self.get_mempool_spent_outpoints()
                utxos = [u for u in utxos if (u["txid"], u["vout"]) not in pending_spends]
            return utxos

    def get_mempool_spent_outpoints(self) -> set:
        spent = set()
        for tx in self.get_mempool_txs():
            for inp in tx.inputs:
                spent.add((inp.prev_txid, inp.prev_vout))
        return spent

    # --- Mempool ---

    def add_mempool_tx(self, tx: Transaction) -> Tuple[bool, str]:
        with self.lock:
            if self.conn.execute("SELECT 1 FROM transactions WHERE txid = ?", (tx.txid,)).fetchone():
                return False, "Transaction already confirmed in chain"
            if self.conn.execute("SELECT 1 FROM mempool WHERE txid = ?", (tx.txid,)).fetchone():
                return False, "Transaction already in mempool"

            spent_set = self.get_mempool_spent_outpoints()
            ok, fee, reason = verify_transaction(tx, self.lookup_utxo, check_spent_set=spent_set)
            if not ok:
                return False, reason

            self.conn.execute(
                "INSERT INTO mempool (txid, raw_tx_json, fee_sats, received_at) VALUES (?, ?, ?, ?)",
                (tx.txid, json.dumps(tx.to_dict()), fee, int(time.time())),
            )
            self.conn.commit()
            return True, f"Accepted into mempool (fee: {sats_to_aia(fee):.8f} %AIA%)"

    def get_mempool_txs(self, limit: int = 500) -> List[Transaction]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT raw_tx_json FROM mempool ORDER BY fee_sats DESC, received_at ASC LIMIT ?",
                (limit,),
            ).fetchall()
            return [Transaction.from_dict(json.loads(r["raw_tx_json"])) for r in rows]

    def get_mempool_summary(self) -> List[Dict[str, Any]]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT txid, fee_sats, received_at FROM mempool ORDER BY fee_sats DESC"
            ).fetchall()
            return [dict(r) for r in rows]

    # --- Wallets ---

    def save_wallet(
        self,
        address: str,
        label: str,
        pubkey_hex: str,
        privkey_pem: str,
        is_encrypted: bool,
        set_active: bool = True,
    ):
        with self.lock:
            if set_active:
                self.conn.execute("UPDATE wallets SET is_active = 0")
            self.conn.execute(
                """
                INSERT OR REPLACE INTO wallets (address, label, pubkey_hex, privkey_pem, is_encrypted, created_at, is_active)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    address,
                    label,
                    pubkey_hex,
                    privkey_pem,
                    1 if is_encrypted else 0,
                    _utc_now_str(),
                    1 if set_active else 0,
                ),
            )
            self.conn.commit()

    def get_active_wallet(self) -> Optional[Dict[str, Any]]:
        with self.lock:
            row = self.conn.execute("SELECT * FROM wallets WHERE is_active = 1 LIMIT 1").fetchone()
            if not row:
                row = self.conn.execute("SELECT * FROM wallets ORDER BY created_at ASC LIMIT 1").fetchone()
            return dict(row) if row else None

    def get_wallet_by_address(self, address: str) -> Optional[Dict[str, Any]]:
        with self.lock:
            row = self.conn.execute("SELECT * FROM wallets WHERE address = ?", (address,)).fetchone()
            return dict(row) if row else None

    def set_active_wallet(self, address: str) -> bool:
        with self.lock:
            exists = self.conn.execute("SELECT 1 FROM wallets WHERE address = ?", (address,)).fetchone()
            if not exists:
                return False
            self.conn.execute("UPDATE wallets SET is_active = 0")
            self.conn.execute("UPDATE wallets SET is_active = 1 WHERE address = ?", (address,))
            self.conn.commit()
            return True

    def list_wallets(self) -> List[Dict[str, Any]]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT address, label, pubkey_hex, is_encrypted, created_at, is_active FROM wallets ORDER BY created_at ASC"
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["balance_sats"] = self.get_balance_sats(d["address"])
                out.append(d)
            return out

    # --- Peers ---

    def save_peer(self, endpoint: str, best_height: int = 0, status: str = "connected"):
        with self.lock:
            self.conn.execute(
                """
                INSERT INTO peers (endpoint, last_seen, best_height, status)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(endpoint) DO UPDATE SET last_seen=excluded.last_seen, best_height=excluded.best_height, status=excluded.status
                """,
                (endpoint, int(time.time()), best_height, status),
            )
            self.conn.commit()

    def list_saved_peers(self) -> List[Dict[str, Any]]:
        with self.lock:
            rows = self.conn.execute("SELECT * FROM peers ORDER BY last_seen DESC").fetchall()
            return [dict(r) for r in rows]

    # --- Full Chain Audit ---

    def verify_entire_chain(self) -> Tuple[bool, str, int]:
        with self.lock:
            blocks = self.get_blocks_range(0, limit=1_000_000)
            if not blocks:
                return False, "Empty blockchain database", 0
            if blocks[0].block_hash != GENESIS_BLOCK.block_hash:
                return False, "Genesis block hash tampered!", 0

            mem_utxos: Dict[Tuple[str, int], Tuple[str, int, bool]] = {}

            def mem_lookup(txid: str, vout: int):
                return mem_utxos.get((txid, vout))

            prev_hash = "0" * 64
            prev_ts_list: List[int] = []
            for h, blk in enumerate(blocks):
                if h > 0:
                    ok, msg, _ = verify_block(
                        blk, h, prev_hash, mem_lookup, prev_timestamps=prev_ts_list[-MTP_WINDOW:]
                    )
                    if not ok:
                        return False, f"Chain corrupted at Block #{h}: {msg}", h
                for tx in blk.transactions:
                    if not tx.is_coinbase:
                        for inp in tx.inputs:
                            op = (inp.prev_txid, inp.prev_vout)
                            if op not in mem_utxos:
                                return False, f"Missing UTXO at Block #{h}: {op}", h
                            addr, amt, _ = mem_utxos[op]
                            mem_utxos[op] = (addr, amt, True)
                    for vout, out in enumerate(tx.outputs):
                        mem_utxos[(tx.txid, vout)] = (out.address, out.amount_sats, False)
                prev_hash = blk.block_hash
                prev_ts_list.append(blk.header.timestamp)

            return True, f"Verified {len(blocks)} blocks (Genesis #0 → #{len(blocks) - 1}, MTP-11 + PoW + ECDSA intact).", len(blocks)

    def close(self):
        with self.lock:
            self.conn.close()

