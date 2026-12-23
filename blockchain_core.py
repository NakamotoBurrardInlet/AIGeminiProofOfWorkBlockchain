# blockchain_core.py
"""
Core Bitcoin-formulated data structures & Proof of A.I. Algorithm (PoAIA) v2.0 consensus.
Upgrades:
- Median-Time-Past (MTP-11) timestamp anti-manipulation rule (Bitcoin BIP-113 style)
- Exact integer atomic accounting (1 %AIA% = 100_000_000 sats) + dust limit protection
- Hybrid EMA-smoothed Bitcoin timespan retarget + consensus-bounded AI swirl [0.75x..1.35x]
- Deterministic basis-point luck factor verified independently by every node
- Zero precision drift on AI multiplier header serialization
"""

import json
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple

from wallet_crypto import (
    ADDRESS_VERSION_BYTE,
    b58check_encode,
    compute_merkle_root,
    dsha256,
    dsha256_hex,
    hash160_blake,
    is_valid_address,
    pubkey_to_address,
    sha256,
    sha256_hex,
    verify_digest_signature,
)

# --- Protocol Constants ---
COIN = 100_000_000                  # 1.00000000 %AIA%
REWARD_SYMBOL = "%AIA%"
INITIAL_BLOCK_REWARD_SATS = 5 * COIN  # 5.0 %AIA%
HALVING_INTERVAL = 210_000          # Bitcoin-style halving cadence
LUCK_FACTOR_MAX_BPS = 1500          # +/- 15.00% deterministic luck modifier
MIN_TX_FEE_SATS = 1_000             # 0.00001000 %AIA%
DUST_LIMIT_SATS = 546               # Bitcoin-standard dust output floor
MTP_WINDOW = 11                     # Median-Time-Past sliding window

# Difficulty & Compact nBits Constants
# GENESIS_BITS = 0x1F0FFFFF -> ~4,096 avg hashes (~15 ms genesis), then smoothly scales
# upward under smoothed BTC retarget + AI swirl to track live CPU hash throughput.
GENESIS_BITS = 0x1F0FFFFF
MAX_TARGET_BITS = 0x1F3FFFFF        # Easiest allowed ceiling
MIN_TARGET_BITS = 0x1D0FFFFF        # Hardest floor (~268M avg hashes for CPU safety)
RETARGET_WINDOW = 10                # Retarget epoch window
BTC_RETARGET_CLAMP_LOW = 0.50       # Max 2x easier per adjustment (smooth curve)
BTC_RETARGET_CLAMP_HIGH = 2.00      # Max 2x harder per adjustment (smooth curve)
AI_MULTIPLIER_MIN = 0.75            # Consensus floor: AI can ease target by at most 25%
AI_MULTIPLIER_MAX = 1.35            # Consensus cap: AI can tighten target by at most 35%
GENESIS_TIMESTAMP = 1766448000      # Fixed UTC epoch for deterministic Genesis Block #0

PROTOCOL_VERSION = 2
MAX_FUTURE_DRIFT_SEC = 7200         # 2-hour future timestamp ceiling
MAX_BLOCK_TXS = 1000                # Safety cap per block


def canonical_json_bytes(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8")


def aia_to_sats(amount_aia: float) -> int:
    return int(round(amount_aia * COIN))


def sats_to_aia(sats: int) -> float:
    return sats / COIN


# --- Median-Time-Past (MTP-11) ---

def compute_median_time_past(timestamps: List[int]) -> int:
    """Bitcoin BIP-113 Median-Time-Past over up to the last 11 block timestamps."""
    if not timestamps:
        return 0
    window = sorted(int(t) for t in timestamps[-MTP_WINDOW:])
    return window[len(window) // 2]


# --- Compact nBits <-> 256-bit Target ---

def bits_to_target(bits: int) -> int:
    size = (bits >> 24) & 0xFF
    mantissa = bits & 0x007FFFFF
    if size <= 3:
        return mantissa >> (8 * (3 - size))
    return mantissa << (8 * (size - 3))


def target_to_bits(target: int) -> int:
    if target <= 0:
        return 0
    raw = target.to_bytes((target.bit_length() + 7) // 8, "big")
    if raw[0] & 0x80:
        raw = b"\x00" + raw
    size = len(raw)
    if size <= 3:
        mantissa = int.from_bytes(raw, "big") << (8 * (3 - size))
    else:
        mantissa = int.from_bytes(raw[:3], "big")
    return (size << 24) | (mantissa & 0x007FFFFF)


MAX_TARGET = bits_to_target(MAX_TARGET_BITS)
MIN_TARGET = bits_to_target(MIN_TARGET_BITS)
GENESIS_TARGET = bits_to_target(GENESIS_BITS)


def bits_to_difficulty(bits: int) -> float:
    target = bits_to_target(bits)
    return (GENESIS_TARGET / float(target)) if target > 0 else 0.0


def difficulty_to_bits(difficulty: float) -> int:
    diff = max(difficulty, GENESIS_TARGET / float(MAX_TARGET))
    target = int(GENESIS_TARGET / diff)
    target = max(MIN_TARGET, min(MAX_TARGET, target))
    return target_to_bits(target)


def block_work_from_bits(bits: int) -> int:
    """Cumulative Proof-of-Work weight used for heaviest-chain fork choice."""
    target = bits_to_target(bits)
    return (1 << 256) // (target + 1)


# --- Reward & Deterministic Luck Consensus ---

def base_subsidy_sats(height: int) -> int:
    halvings = max(0, height) // HALVING_INTERVAL
    return 0 if halvings >= 64 else (INITIAL_BLOCK_REWARD_SATS >> halvings)


def compute_deterministic_luck_bps(prev_block_hash: str, ai_proof_hash: str) -> int:
    """Deterministically derives [-1500, +1500] bps luck from header commitments."""
    digest = sha256(f"{prev_block_hash}:{ai_proof_hash}".encode("utf-8"))
    val = int.from_bytes(digest[:2], "big")
    return (val * (2 * LUCK_FACTOR_MAX_BPS) // 65535) - LUCK_FACTOR_MAX_BPS


def compute_block_reward_sats(height: int, luck_bps: int, fees_sats: int) -> int:
    subsidy = base_subsidy_sats(height)
    if abs(luck_bps) > LUCK_FACTOR_MAX_BPS:
        raise ValueError(f"luck_bps {luck_bps} outside consensus bounds")
    adjusted = subsidy + (subsidy * luck_bps) // 10_000
    return max(0, adjusted) + max(0, fees_sats)


# --- Transactions ---

@dataclass
class TxInput:
    prev_txid: str
    prev_vout: int
    script_sig: str = ""
    pubkey_hex: str = ""

    def unsigned_dict(self) -> Dict[str, Any]:
        return {"prev_txid": self.prev_txid, "prev_vout": self.prev_vout}

    def to_dict(self) -> Dict[str, Any]:
        return {
            "prev_txid": self.prev_txid,
            "prev_vout": self.prev_vout,
            "script_sig": self.script_sig,
            "pubkey_hex": self.pubkey_hex,
        }

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "TxInput":
        return cls(
            prev_txid=str(d["prev_txid"]),
            prev_vout=int(d["prev_vout"]),
            script_sig=str(d.get("script_sig", "")),
            pubkey_hex=str(d.get("pubkey_hex", "")),
        )


@dataclass
class TxOutput:
    address: str
    amount_sats: int

    def to_dict(self) -> Dict[str, Any]:
        return {"address": self.address, "amount_sats": int(self.amount_sats)}

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "TxOutput":
        return cls(address=str(d["address"]), amount_sats=int(d["amount_sats"]))


@dataclass
class Transaction:
    inputs: List[TxInput]
    outputs: List[TxOutput]
    version: int = PROTOCOL_VERSION
    is_coinbase: bool = False
    coinbase_data: str = ""
    locktime: int = 0
    txid: str = ""

    def signing_payload(self) -> bytes:
        obj = {
            "coinbase_data": self.coinbase_data,
            "inputs": [inp.unsigned_dict() for inp in self.inputs],
            "is_coinbase": self.is_coinbase,
            "locktime": self.locktime,
            "outputs": [out.to_dict() for out in self.outputs],
            "version": self.version,
        }
        return canonical_json_bytes(obj)

    def signing_digest(self) -> bytes:
        return dsha256(self.signing_payload())

    def to_dict(self, include_txid: bool = True) -> Dict[str, Any]:
        d = {
            "version": self.version,
            "is_coinbase": self.is_coinbase,
            "coinbase_data": self.coinbase_data,
            "locktime": self.locktime,
            "inputs": [inp.to_dict() for inp in self.inputs],
            "outputs": [out.to_dict() for out in self.outputs],
        }
        if include_txid:
            d["txid"] = self.txid or self.compute_txid()
        return d

    def compute_txid(self) -> str:
        return dsha256_hex(canonical_json_bytes(self.to_dict(include_txid=False)))

    def finalize(self) -> "Transaction":
        self.txid = self.compute_txid()
        return self

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Transaction":
        tx = cls(
            version=int(d.get("version", PROTOCOL_VERSION)),
            is_coinbase=bool(d.get("is_coinbase", False)),
            coinbase_data=str(d.get("coinbase_data", "")),
            locktime=int(d.get("locktime", 0)),
            inputs=[TxInput.from_dict(x) for x in d["inputs"]],
            outputs=[TxOutput.from_dict(x) for x in d["outputs"]],
            txid=str(d.get("txid", "")),
        )
        if not tx.txid:
            tx.txid = tx.compute_txid()
        return tx

    @classmethod
    def create_coinbase(
        cls,
        height: int,
        miner_address: str,
        reward_sats: int,
        ai_proof_hash: str,
        luck_bps: int,
    ) -> "Transaction":
        cb_data = f"H:{height}|AI:{ai_proof_hash[:16]}|LUCK:{luck_bps:+d}bps|v{PROTOCOL_VERSION}"
        tx = cls(
            inputs=[TxInput(prev_txid="0" * 64, prev_vout=0xFFFFFFFF, script_sig=cb_data)],
            outputs=[TxOutput(address=miner_address, amount_sats=reward_sats)],
            is_coinbase=True,
            coinbase_data=cb_data,
        )
        return tx.finalize()


def verify_transaction(
    tx: Transaction,
    utxo_lookup: Callable[[str, int], Optional[Tuple[str, int, bool]]],
    check_spent_set: Optional[set] = None,
) -> Tuple[bool, int, str]:
    """Validate a non-coinbase UTXO spend, ECDSA signatures, dust floor & double-spends."""
    if tx.is_coinbase:
        return False, 0, "Coinbase transaction cannot be validated as normal spend"
    if tx.txid != tx.compute_txid():
        return False, 0, "Transaction ID mismatch"
    if not tx.inputs or not tx.outputs:
        return False, 0, "Transaction must have non-empty inputs and outputs"

    for out in tx.outputs:
        if out.amount_sats < DUST_LIMIT_SATS:
            return False, 0, f"Output below dust limit ({out.amount_sats} < {DUST_LIMIT_SATS} sats)"
        if not is_valid_address(out.address):
            return False, 0, f"Invalid Base58Check recipient address: {out.address}"

    digest = tx.signing_digest()
    seen_outpoints = set()
    total_in = 0

    for inp in tx.inputs:
        outpoint = (inp.prev_txid, inp.prev_vout)
        if outpoint in seen_outpoints:
            return False, 0, f"Duplicate input outpoint inside tx: {outpoint}"
        if check_spent_set is not None and outpoint in check_spent_set:
            return False, 0, f"Double-spend detected within block/mempool: {outpoint}"
        seen_outpoints.add(outpoint)

        utxo = utxo_lookup(inp.prev_txid, inp.prev_vout)
        if utxo is None:
            return False, 0, f"Missing referenced UTXO: {inp.prev_txid[:12]}:{inp.prev_vout}"
        utxo_addr, utxo_amount, is_spent = utxo
        if is_spent:
            return False, 0, f"UTXO already spent: {inp.prev_txid[:12]}:{inp.prev_vout}"

        try:
            derived_addr = pubkey_to_address(bytes.fromhex(inp.pubkey_hex))
        except ValueError:
            return False, 0, "Malformed input public key"

        if derived_addr != utxo_addr:
            return False, 0, "Public key does not match referenced UTXO owner"

        if not verify_digest_signature(inp.pubkey_hex, inp.script_sig, digest):
            return False, 0, "Invalid secp256k1 ECDSA signature"

        total_in += utxo_amount

    total_out = sum(out.amount_sats for out in tx.outputs)
    if total_in < total_out:
        return False, 0, f"Insufficient input value ({total_in} < {total_out})"

    return True, total_in - total_out, "OK"


# --- Block Header & Block ---

@dataclass
class BlockHeader:
    version: int
    height: int
    prev_block_hash: str
    merkle_root: str
    timestamp: int
    bits: int
    nonce: int
    ai_difficulty_factor: float
    ai_model_id: str
    ai_proof_hash: str
    luck_bps: int
    miner_address: str

    def to_canonical_dict(self) -> Dict[str, Any]:
        return {
            "ai_difficulty_factor": round(float(self.ai_difficulty_factor), 6),
            "ai_model_id": self.ai_model_id,
            "ai_proof_hash": self.ai_proof_hash,
            "bits": int(self.bits),
            "height": int(self.height),
            "luck_bps": int(self.luck_bps),
            "merkle_root": self.merkle_root,
            "miner_address": self.miner_address,
            "nonce": int(self.nonce),
            "prev_block_hash": self.prev_block_hash,
            "timestamp": int(self.timestamp),
            "version": int(self.version),
        }

    def serialize_for_pow_split(self) -> Tuple[bytes, bytes]:
        """Pre-split canonical header around nonce for high-speed Python SHA256d grinding."""
        d = self.to_canonical_dict()
        d["nonce"] = "__NONCE_SLOT__"
        raw = canonical_json_bytes(d)
        prefix, suffix = raw.split(b'"__NONCE_SLOT__"', 1)
        return prefix, suffix

    def header_hash(self) -> str:
        return dsha256_hex(canonical_json_bytes(self.to_canonical_dict()))

    def meets_target(self) -> bool:
        return int(self.header_hash(), 16) <= bits_to_target(self.bits)

    @property
    def difficulty(self) -> float:
        return bits_to_difficulty(self.bits)

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "BlockHeader":
        return cls(
            version=int(d.get("version", PROTOCOL_VERSION)),
            height=int(d["height"]),
            prev_block_hash=str(d["prev_block_hash"]),
            merkle_root=str(d["merkle_root"]),
            timestamp=int(d["timestamp"]),
            bits=int(d["bits"]),
            nonce=int(d["nonce"]),
            ai_difficulty_factor=round(float(d["ai_difficulty_factor"]), 6),
            ai_model_id=str(d["ai_model_id"]),
            ai_proof_hash=str(d["ai_proof_hash"]),
            luck_bps=int(d["luck_bps"]),
            miner_address=str(d["miner_address"]),
        )


@dataclass
class Block:
    header: BlockHeader
    transactions: List[Transaction]
    ai_proof_text: str = ""
    ai_swirl_source: str = "local-heuristic"
    mccos_ref: str = ""
    block_hash: str = ""

    def compute_hash(self) -> str:
        return self.header.header_hash()

    def seal(self) -> "Block":
        self.block_hash = self.compute_hash()
        return self

    def to_dict(self) -> Dict[str, Any]:
        return {
            "block_hash": self.block_hash or self.compute_hash(),
            "header": self.header.to_canonical_dict(),
            "transactions": [tx.to_dict() for tx in self.transactions],
            "ai_proof_text": self.ai_proof_text,
            "ai_swirl_source": self.ai_swirl_source,
            "mccos_ref": self.mccos_ref,
        }

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Block":
        blk = cls(
            header=BlockHeader.from_dict(d["header"]),
            transactions=[Transaction.from_dict(x) for x in d["transactions"]],
            ai_proof_text=str(d.get("ai_proof_text", "")),
            ai_swirl_source=str(d.get("ai_swirl_source", "peer")),
            mccos_ref=str(d.get("mccos_ref", "")),
            block_hash=str(d.get("block_hash", "")),
        )
        if not blk.block_hash:
            blk.block_hash = blk.compute_hash()
        return blk


# --- Deterministic Genesis Block ---

def _derive_genesis_address() -> str:
    return b58check_encode(ADDRESS_VERSION_BYTE, hash160_blake(b"PoAIA-Genesis-Burn-Address-v2"))


GENESIS_COINBASE_ADDRESS = _derive_genesis_address()


def build_genesis_block() -> Block:
    """Deterministically constructs & mines Block #0 identically across every node."""
    ai_proof_text = "PoAIA v2 Genesis: Bitcoin SHA256d + MTP-11 + Proof-of-AI Algorithm"
    ai_proof_hash = sha256_hex(ai_proof_text.encode("utf-8"))
    prev_hash = "0" * 64
    luck_bps = compute_deterministic_luck_bps(prev_hash, ai_proof_hash)
    reward_sats = compute_block_reward_sats(0, luck_bps, 0)

    cb = Transaction.create_coinbase(
        height=0,
        miner_address=GENESIS_COINBASE_ADDRESS,
        reward_sats=reward_sats,
        ai_proof_hash=ai_proof_hash,
        luck_bps=luck_bps,
    )
    merkle = compute_merkle_root([cb.txid])

    header = BlockHeader(
        version=PROTOCOL_VERSION,
        height=0,
        prev_block_hash=prev_hash,
        merkle_root=merkle,
        timestamp=GENESIS_TIMESTAMP,
        bits=GENESIS_BITS,
        nonce=0,
        ai_difficulty_factor=1.0,
        ai_model_id="genesis-protocol-v2",
        ai_proof_hash=ai_proof_hash,
        luck_bps=luck_bps,
        miner_address=GENESIS_COINBASE_ADDRESS,
    )
    prefix, suffix = header.serialize_for_pow_split()
    target = bits_to_target(header.bits)
    nonce = 0
    while True:
        h_bytes = dsha256(prefix + str(nonce).encode("ascii") + suffix)
        if int.from_bytes(h_bytes, "big") <= target:
            header.nonce = nonce
            break
        nonce += 1

    return Block(
        header=header,
        transactions=[cb],
        ai_proof_text=ai_proof_text,
        ai_swirl_source="genesis",
    ).seal()


GENESIS_BLOCK = build_genesis_block()
GENESIS_HASH = GENESIS_BLOCK.block_hash


# --- Hybrid Smoothed Bitcoin + AI Difficulty Controller ---

class DifficultyController:
    """
    Combines Bitcoin's timespan retargeting (with exponential interval damping to avoid
    sudden difficulty cliffs) and the consensus-bounded AI Algorithm swirl multiplier.
    """

    @staticmethod
    def compute_btc_base_difficulty(
        recent_headers: List[Tuple[int, int, int]],
        target_block_time: int,
    ) -> float:
        if not recent_headers:
            return 1.0
        last_height, _last_ts, last_bits = recent_headers[-1]
        last_diff = bits_to_difficulty(last_bits)
        min_diff = GENESIS_TARGET / float(MAX_TARGET)
        max_diff = GENESIS_TARGET / float(MIN_TARGET)

        if len(recent_headers) < 2:
            return max(min_diff, last_diff)

        window = recent_headers[-RETARGET_WINDOW:]
        # Weighted average step ratio (ASERT-inspired smoothing over last window)
        weighted_num = 0.0
        weighted_den = 0.0
        n_intervals = len(window) - 1
        for i in range(n_intervals):
            weight = float(i + 1)  # Newer blocks carry slightly higher weight
            dt = max(1.0, float(window[i + 1][1] - window[i][1]))
            weighted_num += weight * float(max(1, target_block_time))
            weighted_den += weight * dt

        ratio = (weighted_num / weighted_den) if weighted_den > 0 else 1.0
        ratio = max(BTC_RETARGET_CLAMP_LOW, min(BTC_RETARGET_CLAMP_HIGH, ratio))

        # Apply full adjustment on retarget boundaries, gentle 25% step damping in between
        if (last_height + 1) % RETARGET_WINDOW == 0 or len(recent_headers) < RETARGET_WINDOW:
            effective_ratio = ratio
        else:
            effective_ratio = 1.0 + 0.25 * (ratio - 1.0)

        new_diff = last_diff * effective_ratio
        return max(min_diff, min(max_diff, new_diff))

    @staticmethod
    def apply_ai_swirl(btc_difficulty: float, ai_multiplier: float) -> Tuple[int, float, float]:
        """Applies consensus-bounded AI multiplier rounded cleanly to header precision."""
        clamped = round(max(AI_MULTIPLIER_MIN, min(AI_MULTIPLIER_MAX, float(ai_multiplier))), 6)
        bits = difficulty_to_bits(btc_difficulty * clamped)
        return bits, bits_to_difficulty(bits), clamped

    @staticmethod
    def deterministic_ai_heuristic(
        prev_hash: str,
        recent_solve_times: List[float],
        mempool_count: int,
        target_block_time: int = 5,
    ) -> Tuple[float, str]:
        """
        Offline PoAIA heuristic derived from block hash entropy, solve-time ratio vs target,
        and mempool transaction backlog pressure.
        """
        entropy = int(prev_hash[-4:], 16) / 65535.0
        swirl = 0.92 + (entropy * 0.16)  # [0.92 .. 1.08]
        pressure = min(0.14, mempool_count * 0.02)
        speed_note = ""
        if recent_solve_times:
            avg_t = sum(recent_solve_times[-5:]) / len(recent_solve_times[-5:])
            ratio = avg_t / max(0.5, float(target_block_time))
            speed_note = f", avg={avg_t:.2f}s"
            if ratio < 0.45:
                swirl += 0.10
            elif ratio > 1.8:
                swirl -= 0.10
        mult = round(max(AI_MULTIPLIER_MIN, min(AI_MULTIPLIER_MAX, swirl + pressure)), 4)
        reason = f"Heuristic entropy+pressure (mempool={mempool_count}{speed_note})"
        return mult, reason


# --- Full Block Consensus Verification ---

def verify_block(
    block: Block,
    expected_height: int,
    expected_prev_hash: str,
    utxo_lookup: Callable[[str, int], Optional[Tuple[str, int, bool]]],
    prev_timestamps: Optional[List[int]] = None,
    now_ts: Optional[int] = None,
) -> Tuple[bool, str, int]:
    """Validates header, MTP-11 timestamp, PoW, AI bounds, Merkle root, TXs & reward."""
    h = block.header
    if now_ts is None:
        now_ts = int(time.time())

    if h.height != expected_height:
        return False, f"Height mismatch: got {h.height}, expected {expected_height}", 0
    if h.prev_block_hash != expected_prev_hash:
        return False, f"Prev hash mismatch at height {h.height}", 0
    if h.timestamp > now_ts + MAX_FUTURE_DRIFT_SEC:
        return False, "Block timestamp too far in the future", 0
    if prev_timestamps:
        mtp = compute_median_time_past(prev_timestamps)
        if h.timestamp <= mtp:
            return False, f"Timestamp {h.timestamp} violates MTP-11 ({mtp})", 0
    if not (AI_MULTIPLIER_MIN <= h.ai_difficulty_factor <= AI_MULTIPLIER_MAX):
        return False, f"AI difficulty factor out of consensus range: {h.ai_difficulty_factor}", 0
    if not (MIN_TARGET <= bits_to_target(h.bits) <= MAX_TARGET):
        return False, f"Block bits outside target bounds: {hex(h.bits)}", 0
    if not is_valid_address(h.miner_address):
        return False, f"Invalid miner Base58Check address: {h.miner_address}", 0

    computed_hash = block.compute_hash()
    if block.block_hash and block.block_hash != computed_hash:
        return False, "Stored block_hash does not match computed header hash", 0
    if int(computed_hash, 16) > bits_to_target(h.bits):
        return False, "Block hash does not satisfy Proof-of-Work target", 0

    expected_luck = compute_deterministic_luck_bps(h.prev_block_hash, h.ai_proof_hash)
    if h.luck_bps != expected_luck:
        return False, f"Deterministic luck_bps mismatch: {h.luck_bps} != {expected_luck}", 0

    if not block.transactions or len(block.transactions) > MAX_BLOCK_TXS:
        return False, f"Block TX count invalid: {len(block.transactions)}", 0
    if not block.transactions[0].is_coinbase:
        return False, "First transaction must be coinbase", 0

    txids = []
    for tx in block.transactions:
        if tx.txid != tx.compute_txid():
            return False, f"Corrupted txid in block: {tx.txid}", 0
        txids.append(tx.txid)
    if compute_merkle_root(txids) != h.merkle_root:
        return False, "Merkle root mismatch", 0

    spent_in_block = set()
    total_fees = 0
    for tx in block.transactions[1:]:
        ok, fee, msg = verify_transaction(tx, utxo_lookup, check_spent_set=spent_in_block)
        if not ok:
            return False, f"Invalid TX {tx.txid[:10]}: {msg}", 0
        for inp in tx.inputs:
            spent_in_block.add((inp.prev_txid, inp.prev_vout))
        total_fees += fee

    coinbase_tx = block.transactions[0]
    cb_total_out = sum(o.amount_sats for o in coinbase_tx.outputs)
    max_reward = compute_block_reward_sats(h.height, h.luck_bps, total_fees)
    if cb_total_out > max_reward:
        return False, f"Coinbase reward {cb_total_out} exceeds limit {max_reward}", 0
    if any(o.amount_sats <= 0 or not is_valid_address(o.address) for o in coinbase_tx.outputs):
        return False, "Invalid coinbase output", 0

    if block.ai_proof_text:
        if sha256_hex(block.ai_proof_text.encode("utf-8")) != h.ai_proof_hash:
            return False, "ai_proof_text does not match header ai_proof_hash", 0

    return True, "OK", total_fees

