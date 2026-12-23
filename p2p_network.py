# p2p_network.py
"""
Real asyncio TCP Peer-to-Peer node protocol for PoAIA v2.0.
Upgrades:
- Chunked GET_BLOCKS/BLOCKS synchronization (removes the 500-block ceiling)
- Self-connection & duplicate node_id protection
- Live bytes_sent / bytes_recv telemetry & PING/PONG latency tracking
"""

import asyncio
import json
import time
from typing import Any, Dict, List, Optional, Tuple

from blockchain_core import GENESIS_HASH, PROTOCOL_VERSION, Block, Transaction

MAX_LINE_BYTES = 16 * 1024 * 1024
SYNC_CHUNK_SIZE = 200


class PeerSession:
    def __init__(self, endpoint: str, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        self.endpoint = endpoint
        self.reader = reader
        self.writer = writer
        self.node_id = ""
        self.best_height = 0
        self.listen_port = 0
        self.latency_ms = 0.0
        self.connected_at = time.time()
        self.last_ping_ts = 0.0
        self.sync_buffer: List[Block] = []

    async def send_msg(self, msg_type: str, payload: Dict[str, Any]) -> int:
        frame = json.dumps({"type": msg_type, "payload": payload}, separators=(",", ":")).encode("utf-8") + b"\n"
        self.writer.write(frame)
        await self.writer.drain()
        return len(frame)

    def close(self):
        try:
            self.writer.close()
        except Exception:
            pass


class P2PNode:
    def __init__(self, manager, host: str = "127.0.0.1", port: int = 18333):
        self.manager = manager
        self.host = host
        self.port = port
        self.server: Optional[asyncio.AbstractServer] = None
        self.peers: Dict[str, PeerSession] = {}
        self.running = False
        self.bytes_sent = 0
        self.bytes_recv = 0
        self._tasks: List[asyncio.Task] = []

    async def start(self):
        self.running = True
        try:
            self.server = await asyncio.start_server(
                self._handle_inbound, self.host, self.port, limit=MAX_LINE_BYTES
            )
        except OSError as e:
            self.manager.log_message(
                f"P2P bind warning on {self.host}:{self.port} ({e}); switching to ephemeral port.", color="gold"
            )
            self.server = await asyncio.start_server(
                self._handle_inbound, self.host, 0, limit=MAX_LINE_BYTES
            )
        if self.server.sockets:
            self.port = self.server.sockets[0].getsockname()[1]
        self.manager.log_message(f"P2P TCP Server listening on {self.host}:{self.port}", color="teal")
        self._tasks.append(asyncio.create_task(self._heartbeat_loop()))

    async def stop(self):
        self.running = False
        for t in list(self._tasks):
            t.cancel()
        self._tasks.clear()
        for session in list(self.peers.values()):
            session.close()
        self.peers.clear()
        self.manager.peer_count = 0
        if self.server is not None:
            self.server.close()
            try:
                await self.server.wait_closed()
            except Exception:
                pass
            self.server = None

    async def _send(self, session: PeerSession, msg_type: str, payload: Dict[str, Any]):
        self.bytes_sent += await session.send_msg(msg_type, payload)

    async def _heartbeat_loop(self):
        while self.running:
            await asyncio.sleep(10)
            for ep, session in list(self.peers.items()):
                try:
                    session.last_ping_ts = time.perf_counter()
                    await self._send(session, "PING", {"ts": time.time()})
                except Exception:
                    self._drop_peer(ep)

    def _drop_peer(self, endpoint: str):
        session = self.peers.pop(endpoint, None)
        if session:
            session.close()
        self.manager.peer_count = len(self.peers)

    async def connect_to_peer(self, host: str, port: int) -> Tuple[bool, str]:
        endpoint = f"{host}:{port}"
        if endpoint in self.peers:
            return True, f"Already connected to {endpoint}"
        if host in ("127.0.0.1", "localhost", "0.0.0.0") and port == self.port:
            return False, "Cannot connect node to itself"
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(host, port, limit=MAX_LINE_BYTES), timeout=5.0
            )
        except Exception as e:
            return False, f"Connection failed to {endpoint}: {e}"

        session = PeerSession(endpoint, reader, writer)
        self.peers[endpoint] = session
        self.manager.peer_count = len(self.peers)
        self.manager.db.save_peer(endpoint, 0, "connected")
        self.manager.log_message(f"P2P connected outbound to peer {endpoint}", color="teal")

        await self._send_hello(session)
        self._tasks.append(asyncio.create_task(self._read_loop(session)))
        return True, f"Connected to {endpoint}"

    async def _handle_inbound(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        peername = writer.get_extra_info("peername")
        endpoint = f"{peername[0]}:{peername[1]}" if peername else f"inbound-{int(time.time())}"
        session = PeerSession(endpoint, reader, writer)
        self.peers[endpoint] = session
        self.manager.peer_count = len(self.peers)
        self.manager.log_message(f"P2P inbound connection from {endpoint}", color="teal")
        await self._send_hello(session)
        await self._read_loop(session)

    async def _send_hello(self, session: PeerSession):
        tip = self.manager.db.get_chain_tip()
        await self._send(
            session,
            "HELLO",
            {
                "version": PROTOCOL_VERSION,
                "node_id": self.manager.node_id,
                "listen_port": self.port,
                "genesis_hash": GENESIS_HASH,
                "best_height": tip["height"] if tip else 0,
                "best_hash": tip["block_hash"] if tip else GENESIS_HASH,
            },
        )

    async def _read_loop(self, session: PeerSession):
        try:
            while self.running:
                line = await session.reader.readline()
                if not line:
                    break
                self.bytes_recv += len(line)
                try:
                    msg = json.loads(line.decode("utf-8"))
                except Exception:
                    continue
                await self._dispatch(session, str(msg.get("type", "")), msg.get("payload", {}))
        except asyncio.CancelledError:
            pass
        except Exception as e:
            self.manager.log_message(f"P2P read error ({session.endpoint}): {e}", color="gold")
        finally:
            self._drop_peer(session.endpoint)

    async def _request_full_sync(self, session: PeerSession):
        session.sync_buffer.clear()
        await self._send(session, "GET_BLOCKS", {"start_height": 0, "limit": SYNC_CHUNK_SIZE})

    async def _dispatch(self, session: PeerSession, mtype: str, payload: Dict[str, Any]):
        if mtype == "HELLO":
            if payload.get("genesis_hash") != GENESIS_HASH:
                self.manager.log_message(f"Peer {session.endpoint} rejected: genesis mismatch.", color="red")
                self._drop_peer(session.endpoint)
                return
            peer_nid = str(payload.get("node_id", ""))
            if peer_nid == self.manager.node_id:
                self._drop_peer(session.endpoint)
                return
            session.node_id = peer_nid
            session.best_height = int(payload.get("best_height", 0))
            session.listen_port = int(payload.get("listen_port", 0))
            self.manager.db.save_peer(session.endpoint, session.best_height, "connected")
            local_tip = self.manager.db.get_chain_tip()
            local_h = local_tip["height"] if local_tip else 0
            await self._send(session, "VERACK", {"best_height": local_h})
            if session.best_height > local_h:
                await self._request_full_sync(session)

        elif mtype == "VERACK":
            peer_h = int(payload.get("best_height", 0))
            session.best_height = max(session.best_height, peer_h)
            local_tip = self.manager.db.get_chain_tip()
            local_h = local_tip["height"] if local_tip else 0
            if peer_h > local_h:
                await self._request_full_sync(session)

        elif mtype == "PING":
            await self._send(session, "PONG", {"ts": payload.get("ts", time.time())})

        elif mtype == "PONG":
            if session.last_ping_ts > 0:
                session.latency_ms = (time.perf_counter() - session.last_ping_ts) * 1000.0

        elif mtype == "GET_BLOCKS":
            start = max(0, int(payload.get("start_height", 0)))
            limit = min(SYNC_CHUNK_SIZE, max(1, int(payload.get("limit", SYNC_CHUNK_SIZE))))
            blocks = self.manager.db.get_blocks_range(start, limit + 1)
            has_more = len(blocks) > limit
            chunk = blocks[:limit]
            await self._send(
                session,
                "BLOCKS",
                {
                    "blocks": [b.to_dict() for b in chunk],
                    "next_start": start + len(chunk),
                    "has_more": has_more,
                },
            )

        elif mtype == "BLOCKS":
            raw_list = payload.get("blocks", [])
            if raw_list:
                session.sync_buffer.extend(Block.from_dict(x) for x in raw_list)
            if payload.get("has_more"):
                nxt = int(payload.get("next_start", len(session.sync_buffer)))
                await self._send(session, "GET_BLOCKS", {"start_height": nxt, "limit": SYNC_CHUNK_SIZE})
            elif session.sync_buffer:
                full_chain = session.sync_buffer
                session.sync_buffer = []
                accepted, msg = self.manager.handle_peer_chain(full_chain, session.endpoint)
                if accepted:
                    session.best_height = full_chain[-1].header.height
                    self.manager.log_message(f"P2P SYNC WIN ({session.endpoint}): {msg}", color="teal")

        elif mtype == "INV_BLOCK":
            raw_blk = payload.get("block")
            if raw_blk:
                blk = Block.from_dict(raw_blk)
                accepted, msg = self.manager.handle_peer_block(blk, session.endpoint)
                if accepted:
                    session.best_height = max(session.best_height, blk.header.height)
                    await self.broadcast_block(blk, exclude=session.endpoint)
                elif "Prev hash mismatch" in msg or "Height mismatch" in msg:
                    await self._request_full_sync(session)

        elif mtype == "INV_TX":
            raw_tx = payload.get("tx")
            if raw_tx:
                tx = Transaction.from_dict(raw_tx)
                ok, msg = self.manager.db.add_mempool_tx(tx)
                if ok:
                    self.manager.log_message(
                        f"P2P TX accepted ({session.endpoint}): {tx.txid[:12]}... — {msg}", color="gold"
                    )
                    await self.broadcast_tx(tx, exclude=session.endpoint)

    async def broadcast_block(self, block: Block, exclude: Optional[str] = None):
        data = {"block": block.to_dict()}
        for ep, session in list(self.peers.items()):
            if ep == exclude:
                continue
            try:
                await self._send(session, "INV_BLOCK", data)
            except Exception:
                self._drop_peer(ep)

    async def broadcast_tx(self, tx: Transaction, exclude: Optional[str] = None):
        data = {"tx": tx.to_dict()}
        for ep, session in list(self.peers.items()):
            if ep == exclude:
                continue
            try:
                await self._send(session, "INV_TX", data)
            except Exception:
                self._drop_peer(ep)

    def get_peer_rows(self) -> List[Dict[str, Any]]:
        return [
            {
                "endpoint": s.endpoint,
                "node_id": s.node_id or "handshaking",
                "best_height": s.best_height,
                "latency_ms": round(s.latency_ms, 1),
                "status": "connected",
            }
            for s in self.peers.values()
        ]

