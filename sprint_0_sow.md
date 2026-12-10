# CS 457 Project Statement of Work (SOW) & Protocol Specification

**Student Name:** Austin Reynolds
**Date:** 2026-09-23 (revised for Sprint 2 and Sprint 5)
**Course:** CS 457 - Computer Networks
**Target Server Domain:** `server.reynolds.edu`
**Git Repository:** https://github.com/AustinTaylorReynolds/cs457-networked-battleship

---

## 1. Game Selection & Scope (Sprint 0)

### 1.1 Game Overview
- **Chosen Game:** Battleship
- **Player Capacity:** 2 players (simulated via 2 CML client nodes)
- **Game Summary:** Players begin by placing their fleet on a 10x10 grid. The fleet has five ships: one 1x5, one 1x4, two 1x3, and one 1x2. Players then take turns declaring a coordinate on the opponent's grid. If the opponent has a ship on that cell, a hit is declared; otherwise a miss is declared. When every cell of a ship has been hit, that ship is sunk. Players alternate turns until one player has all of their ships sunk. That player loses and the other player wins.

### 1.2 Core Game Rules & Win/Draw Conditions
- **Turn Mechanics:** The server enforces turns, so only the active player may fire. The first player is chosen randomly by the server, and turns alternate after every valid shot. A hit does not grant an extra turn. A player cannot fire at the same cell twice.
- **Victory Condition:** The first player to have all of their ships sunk loses, and the opposing player wins.
- **Draw/Tie Condition:** There is no draw in Battleship. If a player quits before a victor is declared (during ship placement or battle), the remaining player **wins by forfeit**. *(Revised in Sprint 5: an abrupt network drop holds the player's seat for a 60 s grace period so they can reconnect with no state lost. Only a quit or an expired grace period forfeits. See [`sprint_1_protocol.md`](sprint_1_protocol.md) Section 3.)*
- **Scoring:** Two values are tracked. *Round hits* is the number of hits each player has scored in the current round. *Session wins* is the number of rounds each player has won, kept in server memory (keyed by the display name sent in `CONNECT`) until the server process exits.

---

## 2. Application-Layer Messaging Protocol Blueprint (Sprint 1 Deliverable, revised in Sprint 2)

The complete schemas, samples, and error codes are in [`sprint_1_protocol.md`](sprint_1_protocol.md). A summary follows.

### 2.1 Message Transport & Serialization Format
- **Transport Protocol:** TCP
- **Serialization Format:** JSON encoded in UTF-8
- **Framing Rule (Length-Prefixed Framing):** Every message is preceded by a 4-byte unsigned integer in network byte order (big-endian, `struct` format `!I`) giving the exact byte length of the JSON payload that follows. The receiver reads exactly 4 bytes, then loops with a `recv_exact(sock, n)` helper until exactly `N` payload bytes have been accumulated, which handles TCP fragmentation and coalescing.

#### Framing Example
- *Wire Stream Example (continuous stream):*
  `[4-Byte Length: 0x00000045 (69 bytes)] {"msg_type": "CONNECT", "player_id": "Austin", "timestamp": 1727000000} [4-Byte Length: 0x0000005C (92 bytes)] {"msg_type": "MOVE", "player_id": "Player_1", "payload": {"row": 0, "col": 2}, "timestamp": 1727000005}`
- *JSON Schema Definition (MOVE):*
  ```json
  {
    "msg_type": "MOVE",
    "player_id": "Player_1",
    "payload": { "row": 0, "col": 2 },
    "timestamp": 1727000005
  }
  ```

### 2.2 Message Schema Definitions

#### Message Types:
1. `CONNECT` (Client -> Server): Request to join the game room, carrying a display name.
2. `JOINED` (Server -> Client): Acknowledges the join and assigns the role `Player_1` or `Player_2`.
3. `LOBBY_WAIT` (Server -> Client): Notification that the server is waiting for Player 2.
4. `GAME_START` (Server -> Clients): Both players are present; begin ship placement.
5. `PLACE_SHIPS` (Client -> Server): Submits the full fleet layout (ship name, starting row/col, orientation).
6. `PLACEMENT_OK` (Server -> Client): Fleet accepted; reports whether the opponent is ready.
7. `BATTLE_START` (Server -> Clients): Both fleets placed; names the randomly chosen first player.
8. `MOVE` (Client -> Server): Active player fires at a row/col coordinate.
9. `STATE_UPDATE` (Server -> Clients): Result of the shot (`HIT`, `MISS`, or `SUNK` with ship name), fired cell, next active turn, round hits, ships remaining, and session wins.
10. `GAME_OVER` (Server -> Clients): Winner, reason (`ALL_SHIPS_SUNK` or `FORFEIT`), final hits, and session wins.
11. `ERROR` (Server -> Client): Invalid move, out-of-turn action, bad placement, wrong phase, malformed packet, or full server.
12. `DISCONNECT` (Client -> Server): Intentional departure, treated as a forfeit.

### 2.3 Game State Machine (FSM) Design (Sprint 1 Deliverable, revised in Sprint 2)
- **State Transitions:** `INIT` -> `WAITING_FOR_PLAYERS` -> `PLACING_SHIPS` -> `PLAYER_TURN` -> `EVALUATE_MOVE` -> `GAME_OVER` -> `CLEANUP` -> `WAITING_FOR_PLAYERS`. Invalid or out-of-turn messages keep the FSM in its current state and return an `ERROR`. A disconnect in `PLACING_SHIPS`, `PLAYER_TURN`, or `EVALUATE_MOVE` moves directly to `GAME_OVER` as a forfeit win. A disconnect in `WAITING_FOR_PLAYERS` goes straight to `CLEANUP`.
- The full diagram is in [`sprint_1_fsm.md`](sprint_1_fsm.md).

```mermaid
stateDiagram-v2
    [*] --> INIT
    INIT --> WAITING_FOR_PLAYERS : Server started and listening
    WAITING_FOR_PLAYERS --> PLACING_SHIPS : 2 clients connected
    WAITING_FOR_PLAYERS --> CLEANUP : Lone client disconnects
    PLACING_SHIPS --> PLAYER_TURN : Both fleets valid
    PLACING_SHIPS --> GAME_OVER : Disconnect (forfeit)
    PLAYER_TURN --> EVALUATE_MOVE : Valid MOVE from active player
    PLAYER_TURN --> PLAYER_TURN : Invalid or out-of-turn (ERROR)
    PLAYER_TURN --> GAME_OVER : Disconnect (forfeit)
    EVALUATE_MOVE --> PLAYER_TURN : HIT, MISS, or SUNK with ships left
    EVALUATE_MOVE --> GAME_OVER : Last ship sunk or disconnect
    GAME_OVER --> CLEANUP : Broadcast final results
    CLEANUP --> WAITING_FOR_PLAYERS : Reset round state
```

---

## 3. Game Behavior & Server Concurrency Architecture (Sprint 2 Deliverable)

The full analysis, shared-state table, and sequence diagrams are in [`sprint_2_concurrency.md`](sprint_2_concurrency.md).

### 3.1 Server Concurrency Strategy
- **Architecture Choice:** Multi-threading (`threading.Thread`). The main thread runs the `accept()` loop and spawns one daemon handler thread per client. Each handler runs a blocking receive loop built on `recv_exact`, so a slow client only blocks its own thread and the main loop stays free to accept connections (a third connection is rejected with `ERROR: SERVER_FULL`).
- **Synchronization Logic:** One global `threading.Lock` (`state_lock`) protects all shared game state: the FSM state, the client socket list, both boards, fired-cell sets, remaining ship cells, the ready set, the active turn, round hits, and session wins. Every message handler follows the same sequence: acquire the lock, validate, mutate state, broadcast, release (via `with state_lock:`). Blocking `recv` calls never happen while the lock is held, and the lock is never acquired twice by the same thread. Sends use `sendall` with a timeout and run under the lock, so frames from different threads are never interleaved and both clients see updates in the same order.

### 3.2 State & Score Synchronization Across Clients
- **Turn Enforcement:** Under the lock, the server checks that the FSM is in `PLAYER_TURN`, that the `player_id` matches the role bound to the sending socket, that the sender is the `active_turn` player, that row and col are within 0-9, and that the cell has not been fired on before. Any failure returns an `ERROR` to the sender only and leaves state unchanged. On success the server flips `active_turn` and broadcasts the new turn in a `STATE_UPDATE` to both clients.
- **Score & Board Synchronization:** Round hits, ships remaining, and session wins are updated in the same locked section as the shot result. The server sends one `STATE_UPDATE` containing the shot result and full score table to both clients before releasing the lock. At round end it broadcasts `GAME_OVER` with final hits and updated wins. Clients redraw only from these server messages, so both screens stay synchronized. The defender learns which cell was hit from the `row`/`col` fields in the same broadcast.

---

## 4. Coding & AI Implementation Plan (Sprint 3)

- **Permitted AI Tools:** Google Gemini and Claude.ai.
- **AI Prompting & Constraint Strategy:** Constrain the AI with a fixed system prompt (see [`ai_prompts.md`](ai_prompts.md)) that states the exact framing rule (4-byte `!I` length prefix, `recv_exact` accumulation loop), the JSON schemas from `sprint_1_protocol.md`, the 10x10 bounds check, the lock protocol from `sprint_2_concurrency.md`, and the disconnect handling (EOF, `ConnectionResetError`, `BrokenPipeError`) that leads to a forfeit transition. Generated code is checked against the blueprint and FSM before it is accepted.
- **Implementation Risk Management:** [Fill in your plan, e.g. build and test framing first, then lobby, then placement, then battle, then disconnect handling, with time estimates per stage]

---

## 5. CML Single-Router Topology & Wireshark Deployment Plan (Sprint 4 & 5 Deliverable, revised for Sprint 4)

Sprint 4 replaced the earlier two-router (R1/R2 backbone) plan with a single Cisco IOSv router. All three subnets attach directly to R1, so no inter-router routing is needed. The lab file is [`sprint_4_topology.yaml`](sprint_4_topology.yaml) and the procedure is [`docs/sprint_4_runbook.md`](docs/sprint_4_runbook.md).

### 5.1 Subnet & Router Design
- **Subnet A (Client 1, `ar-Client1`):** `192.168.10.0/24`, gateway `192.168.10.1` on R1 `Gi0/1`
- **Subnet B (Client 2, `ar-Client2`):** `192.168.11.0/24`, gateway `192.168.11.1` on R1 `Gi0/2`
- **Subnet C (Game Server, `ar-Server`):** `192.168.20.0/24`, gateway `192.168.20.1` on R1 `Gi0/3`
- **Outside:** R1 `Gi0/0` gets its address by DHCP from the CML External Connector (NAT, `192.168.255.0/24`), with PAT (`ip nat inside source list 1 interface Gi0/0 overload`) for all three internal subnets.

### 5.2 DHCP Pools & DNS Configuration
- **R1 DHCP Pool `CLIENT1_POOL`:** `192.168.10.0/24` (`.1` excluded), gateway `192.168.10.1`, DNS `192.168.10.1`.
- **R1 DHCP Pool `CLIENT2_POOL`:** `192.168.11.0/24` (`.1` excluded), gateway `192.168.11.1`, DNS `192.168.11.1`.
- **Game Server:** static `192.168.20.100/24`, default gateway `192.168.20.1`, resolver `192.168.20.1`.
- **R1 Authoritative DNS:** `ip dns server` with static A record `ip host server.reynolds.edu 192.168.20.100`.

### 5.3 Deployment Strategy & Wireshark Trace Capture
- **CML Deployment Strategy:** Run `server.py -p 8080` on `ar-Server` (`192.168.20.100`) and `client.py -i server.reynolds.edu -p 8080` on `ar-Client1` and `ar-Client2`. The client resolves the FQDN through R1 with `socket.gethostbyname()` (IPv4 only).
- **Wireshark Trace Capture:** Capture the DNS Standard Query and Response for `server.reynolds.edu` on the R1 `Gi0/1` ↔ `ar-Client1` link (`sprint_4_dns_lookup.pcap`). The DHCP capture requirement was removed in Sprint 4.
