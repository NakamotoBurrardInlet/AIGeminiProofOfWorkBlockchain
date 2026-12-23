# ai_algo_engine.py
"""
Asynchronous Core Engine for Proof of A.I. Algorithm (PoAIA) v2.0.
Upgrades:
- Non-overlapping strided multi-thread PoW grinding (1..4 threads, GIL released by OpenSSL SHA256)
- Strict monotonic MTP-11 timestamping on minted blocks
- Instant interruptible cooldown wait (asyncio.Event)
- EMA-smoothed hashrate metrics & clean reusable executor across Start/Stop cycles
"""

import asyncio
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Optional, Tuple

from blockchain_core import (
    MTP_WINDOW,
    PROTOCOL_VERSION,
    Block,
    BlockHeader,
    DifficultyController,
    Transaction,
    bits_to_target,
    compute_block_reward_sats,
    compute_deterministic_luck_bps,
    compute_median_time_past,
    compute_merkle_root,
    verify_transaction,
)
from wallet_crypto import dsha256, sha256_hex


def _grind_pow_slice(
    prefix: bytes,
    suffix: bytes,
    target: int,
    start_nonce: int,
    end_nonce: int,
    abort_event: threading.Event,
) -> Tuple[Optional[int], str, int]:
    """Executes real Bitcoin-style double-SHA256 PoW nonce grinding in a worker thread."""
    nonce = start_nonce
    checked = 0
    while nonce < end_nonce:
        if abort_event.is_set():
            return None, "", checked
        h_bytes = dsha256(prefix + str(nonce).encode("ascii") + suffix)
        checked += 1
        if int.from_bytes(h_bytes, "big") <= target:
            abort_event.set()  # Signal sibling worker threads to stop immediately
            return nonce, h_bytes.hex(), checked
        nonce += 1
    return None, "", checked


class AIAlgoEngine:
    """Asynchronous PoAIA Engine preserving original class interface & constants."""

    BASE_DIFFICULTY = 1.0
    DIFFICULTY_SWIRL_RANGE = 0.35
    MAX_PEERS = 30
    MIN_PEERS = 0

    def __init__(self, manager, miner_threads: int = 1):
        self.manager = manager
        self.miner_threads = max(1, min(4, int(miner_threads)))
        self.running = False
        self.task: Optional[asyncio.Task] = None
        self.engine_start_time: Optional[datetime] = None
        self.abort_mining = threading.Event()
        self._stop_event: Optional[asyncio.Event] = None
        self.executor = ThreadPoolExecutor(max_workers=self.miner_threads, thread_name_prefix="PoAIA_Miner")
        self.current_hashrate_hps = 0.0
        self.last_hashrate_hps = 0.0
        self.current_attempts = 0
        self.current_phase = "Idle"

    def set_miner_threads(self, count: int):
        new_count = max(1, min(4, int(count)))
        if new_count == self.miner_threads:
            return
        self.miner_threads = new_count
        if not self.running:
            self.executor.shutdown(wait=False)
            self.executor = ThreadPoolExecutor(max_workers=self.miner_threads, thread_name_prefix="PoAIA_Miner")

    async def start_engine(self):
        self.running = True
        self.abort_mining.clear()
        self._stop_event = asyncio.Event()
        self.engine_start_time = datetime.now()
        self.manager.log_message(
            f"Async PoAIA v2 Engine started at {self.engine_start_time.strftime('%H:%M:%S')} "
            f"(Target: {self.manager.BLOCK_TIME_SECONDS}s | Threads: {self.miner_threads})",
            color="teal",
        )

        if not self.manager.p2p.running:
            await self.manager.p2p.start()

        for ep in list(self.manager.bootstrap_peers):
            if ":" in ep:
                host, port_s = ep.rsplit(":", 1)
                try:
                    await self.manager.p2p.connect_to_peer(host.strip(), int(port_s.strip()))
                except ValueError:
                    pass

        try:
            while self.running:
                self.abort_mining.clear()
                self.current_attempts = 0
                cycle_start = time.perf_counter()

                tip = self.manager.db.get_chain_tip()
                target_height = (tip["height"] + 1) if tip else 1
                prev_hash = tip["block_hash"] if tip else ("0" * 64)
                prev_ts = self.manager.db.get_recent_timestamps(MTP_WINDOW)
                mtp = compute_median_time_past(prev_ts)

                # 1. Smoothed Bitcoin-style base difficulty
                btc_diff = self._calculate_dynamic_difficulty()
                self.manager.log_message(
                    f"\n[CYCLE START] Block #{target_height} | Prev: {prev_hash[:14]}... | "
                    f"BTC Base Diff: {btc_diff:.4f} | MTP-11: {mtp}",
                    color="gold",
                )

                # 2. Gather valid mempool transactions (strict UTXO + dust verification)
                mempool_txs = self.manager.db.get_mempool_txs(limit=200)
                valid_txs = []
                spent_in_block = set()
                total_fees = 0
                for tx in mempool_txs:
                    ok, fee, _ = verify_transaction(tx, self.manager.db.lookup_utxo, spent_in_block)
                    if ok:
                        valid_txs.append(tx)
                        total_fees += fee
                        for inp in tx.inputs:
                            spent_in_block.add((inp.prev_txid, inp.prev_vout))

                # 3. AI Algorithm Proof & Difficulty Swirl
                self.current_phase = f"AI Solving (#{target_height})"
                ai_proof_text, ai_mult, ai_model, ai_source, ai_summary = (
                    await self.manager.solve_block_encryption(
                        btc_difficulty=btc_diff,
                        height=target_height,
                        prev_hash=prev_hash,
                        mempool_count=len(valid_txs),
                    )
                )
                if not self.running:
                    break
                if self.abort_mining.is_set():
                    self.manager.log_message(f"Block #{target_height} preempted by peer block.", color="gold")
                    continue

                bits, final_diff, clamped_mult = DifficultyController.apply_ai_swirl(btc_diff, ai_mult)
                target = bits_to_target(bits)
                ai_proof_hash = sha256_hex(ai_proof_text.encode("utf-8"))

                # 4. Lock deterministic luck bps, coinbase reward & Merkle root
                luck_bps = compute_deterministic_luck_bps(prev_hash, ai_proof_hash)
                reward_sats = compute_block_reward_sats(target_height, luck_bps, total_fees)
                coinbase_tx = Transaction.create_coinbase(
                    height=target_height,
                    miner_address=self.manager.wallet_address,
                    reward_sats=reward_sats,
                    ai_proof_hash=ai_proof_hash,
                    luck_bps=luck_bps,
                )
                all_txs = [coinbase_tx] + valid_txs
                merkle_root = compute_merkle_root([tx.txid for tx in all_txs])

                block_ts = max(int(time.time()), mtp + 1)
                header = BlockHeader(
                    version=PROTOCOL_VERSION,
                    height=target_height,
                    prev_block_hash=prev_hash,
                    merkle_root=merkle_root,
                    timestamp=block_ts,
                    bits=bits,
                    nonce=0,
                    ai_difficulty_factor=clamped_mult,
                    ai_model_id=ai_model,
                    ai_proof_hash=ai_proof_hash,
                    luck_bps=luck_bps,
                    miner_address=self.manager.wallet_address,
                )

                self.manager.log_message(
                    f"AI Swirl: x{clamped_mult:.4f} ({ai_source}) -> Final Diff: {final_diff:.4f} | "
                    f"Bits: {hex(bits)} | TXs: {len(all_txs)} | Reward: {reward_sats / 1e8:.4f} %AIA% ({luck_bps:+d} bps)",
                    color="gold",
                )

                # 5. Real multi-thread double-SHA256 PoW mining
                self.current_phase = f"PoW Mining (#{target_height})"
                win_nonce, _win_hash, attempts = await self._run_pow_mining(header, target, mtp)
                solve_time = time.perf_counter() - cycle_start

                if win_nonce is not None and self.running:
                    header.nonce = win_nonce
                    mined_block = Block(
                        header=header,
                        transactions=all_txs,
                        ai_proof_text=ai_proof_text,
                        ai_swirl_source=ai_source,
                    ).seal()

                    ok, status_msg = self.manager.distribute_reward(
                        mined_block=mined_block,
                        btc_diff=btc_diff,
                        solve_time=solve_time,
                        attempts=attempts,
                        ai_summary=ai_summary,
                    )
                    if ok:
                        await self.manager.p2p.broadcast_block(mined_block)
                    else:
                        self.manager.log_message(f"Local block rejected: {status_msg}", color="red")
                elif self.running:
                    self.manager.log_message(
                        f"Mining race ended for #{target_height} (peer won height or stopped).", color="gold"
                    )

                if not self.running:
                    break

                # 6. Interruptible cooldown pacing
                elapsed = time.perf_counter() - cycle_start
                wait_sec = max(0.2, self.manager.BLOCK_TIME_SECONDS - elapsed)
                self.current_phase = f"Cooldown ({wait_sec:.1f}s)"
                self.manager.log_message(
                    f"Cycle complete in {elapsed:.2f}s ({attempts:,} hashes). Next cycle in {wait_sec:.1f}s...",
                    color="teal",
                )
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=wait_sec)
                    break
                except asyncio.TimeoutError:
                    pass

        except asyncio.CancelledError:
            self.manager.log_message("Async PoAIA Engine task cancelled cleanly.", color="red")
        finally:
            self.current_phase = "Stopped"
            self.current_hashrate_hps = 0.0
            await self.manager.p2p.stop()
            self.running = False

    async def _run_pow_mining(
        self, header: BlockHeader, target: int, mtp: int
    ) -> Tuple[Optional[int], str, int]:
        prefix, suffix = header.serialize_for_pow_split()
        loop = asyncio.get_running_loop()
        slice_size = 25_000
        base_nonce = 0
        total_checked = 0
        t0 = time.perf_counter()
        worker_abort = threading.Event()

        while self.running and not self.abort_mining.is_set():
            worker_abort.clear()
            tasks = []
            for tid in range(self.miner_threads):
                start_n = base_nonce + tid * slice_size
                end_n = start_n + slice_size
                tasks.append(
                    loop.run_in_executor(
                        self.executor, _grind_pow_slice, prefix, suffix, target, start_n, end_n, worker_abort
                    )
                )

            results = await asyncio.gather(*tasks)
            batch_checked = 0
            winner: Optional[int] = None
            win_hash = ""
            for found_nonce, found_hash, checked in results:
                batch_checked += checked
                if found_nonce is not None and winner is None:
                    winner = found_nonce
                    win_hash = found_hash

            total_checked += batch_checked
            self.current_attempts = total_checked
            dt = max(1e-6, time.perf_counter() - t0)
            instant_hps = total_checked / dt
            self.current_hashrate_hps = (
                0.7 * instant_hps + 0.3 * self.current_hashrate_hps
                if self.current_hashrate_hps > 0
                else instant_hps
            )
            self.last_hashrate_hps = self.current_hashrate_hps

            if winner is not None and not self.abort_mining.is_set():
                return winner, win_hash, total_checked

            base_nonce += self.miner_threads * slice_size
            await asyncio.sleep(0)

            # Refresh timestamp cleanly every ~2M hashes if grinding takes several seconds
            if base_nonce % 2_000_000 == 0:
                header.timestamp = max(int(time.time()), mtp + 1)
                prefix, suffix = header.serialize_for_pow_split()

        return None, "", total_checked

    def _calculate_dynamic_difficulty(self) -> float:
        headers = self.manager.db.get_recent_headers(limit=20)
        return DifficultyController.compute_btc_base_difficulty(headers, self.manager.BLOCK_TIME_SECONDS)

    def notify_peer_block_won(self):
        self.abort_mining.set()

    def stop_engine(self):
        self.running = False
        self.abort_mining.set()
        if self._stop_event is not None:
            self._stop_event.set()
        if self.task and not self.task.done():
            self.task.cancel()

    def shutdown_executor(self):
        self.abort_mining.set()
        self.executor.shutdown(wait=False)

