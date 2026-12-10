# Application Protocol Blueprint (v3, Sprint 5 revision)

> **Sprint 5 changes:** abrupt drops no longer forfeit. New messages `PLAYER_DISCONNECTED` (2.13) and `STATE_RESUME` (2.14), new error `NAME_TAKEN`, new `GAME_OVER` reason `RECONNECT_TIMEOUT`, and a rewritten Section 3 (connection lifecycle and reconnection).

## 1. Transport Layer & Packet Framing
* **Transport Protocol:** TCP
* **Serialization Format:** Structured JSON encoded in UTF-8.
* **Framing Mechanism (Option B):** Length-Prefixed Framing. Every message is preceded by a 4-byte unsigned integer in Network Byte Order (Big-Endian, `struct` format `!I`) giving the exact byte length of the JSON payload that follows.

### 1.1 TCP Stream Boundary Handling
1. Read exactly 4 bytes (via `recv_exact(sock, 4)`) to get the payload length `N`.
2. Loop, accumulating chunks until exactly `N` bytes are received, then decode and `json.loads`.

**Wire Stream Example (continuous stream):**
`[4-Byte Length: 0x00000045 (69 bytes)] {"msg_type": "CONNECT", "player_id": "Austin", "timestamp": 1727000000} [4-Byte Length: 0x0000005C (92 bytes)] {"msg_type": "MOVE", "player_id": "Player_1", "payload": {"row": 0, "col": 2}, "timestamp": 1727000005}`

### 1.2 Identity Convention
* `CONNECT.player_id` is a display name chosen by the user (e.g. `"Austin"`).
* After the server replies with `JOINED`, the client uses the `assigned_role` (`"Player_1"` or `"Player_2"`) as `player_id` in every later message.
* Display names are unique within a round (`NAME_TAKEN` otherwise), because the name is what identifies a returning player on reconnect (Section 3.4).

### 1.3 Ship Fleet and Board
* Board: 10x10, rows and columns 0-9.
* Fleet (5 ships): `CARRIER` (5), `BATTLESHIP` (4), `CRUISER` (3), `SUBMARINE` (3), `DESTROYER` (2).
* Ships are straight lines (`H` = extends toward increasing col, `V` = extends toward increasing row), must be fully in bounds, and must not overlap.

---

## 2. Message Schemas

| # | `msg_type` | Direction | Purpose |
|---|---|---|---|
| 1 | `CONNECT` | Client -> Server | Request to join the game room |
| 2 | `JOINED` | Server -> Client | Acknowledges join and assigns a role |
| 3 | `LOBBY_WAIT` | Server -> Client | Waiting for the second player |
| 4 | `GAME_START` | Server -> Clients | Both players present; begin ship placement |
| 5 | `PLACE_SHIPS` | Client -> Server | Submit the full fleet layout |
| 6 | `PLACEMENT_OK` | Server -> Client | Fleet accepted; reports whether opponent is ready |
| 7 | `BATTLE_START` | Server -> Clients | Both fleets placed; names the first active player |
| 8 | `MOVE` | Client -> Server | Active player fires at a coordinate |
| 9 | `STATE_UPDATE` | Server -> Clients | Result of a shot, scores, and next turn |
| 10 | `GAME_OVER` | Server -> Clients | Winner, reason, final scores |
| 11 | `ERROR` | Server -> Client | Invalid, out-of-turn, or malformed request |
| 12 | `DISCONNECT` | Client -> Server | Intentional departure (forfeit) |
| 13 | `PLAYER_DISCONNECTED` | Server -> Client | Opponent dropped; their seat is held for the grace period |
| 14 | `STATE_RESUME` | Server -> Clients | Full snapshot after a player reconnects (sent to both) |

### 2.1 CONNECT
```json
{ "msg_type": "CONNECT", "player_id": "Austin", "timestamp": 1727000000 }
```

### 2.2 JOINED
```json
{ "msg_type": "JOINED", "assigned_role": "Player_1", "message": "Joined as Player 1." }
```

### 2.3 LOBBY_WAIT
Sent only to the first player while the second has not connected.
```json
{ "msg_type": "LOBBY_WAIT", "message": "Waiting for Player 2 to join..." }
```

### 2.4 GAME_START
```json
{
  "msg_type": "GAME_START",
  "assigned_role": "Player_1",
  "opponent_name": "Sam",
  "message": "Game starting. Place your ships."
}
```

### 2.5 PLACE_SHIPS
```json
{
  "msg_type": "PLACE_SHIPS",
  "player_id": "Player_1",
  "payload": {
    "ships": [
      { "name": "CARRIER",    "row": 0, "col": 0, "orientation": "H" },
      { "name": "BATTLESHIP", "row": 2, "col": 1, "orientation": "V" },
      { "name": "CRUISER",    "row": 5, "col": 5, "orientation": "H" },
      { "name": "SUBMARINE",  "row": 8, "col": 0, "orientation": "H" },
      { "name": "DESTROYER",  "row": 9, "col": 7, "orientation": "H" }
    ]
  },
  "timestamp": 1727000003
}
```

### 2.6 PLACEMENT_OK
```json
{ "msg_type": "PLACEMENT_OK", "opponent_ready": false, "message": "Fleet accepted. Waiting for opponent." }
```

### 2.7 BATTLE_START
First player is chosen randomly by the server.
```json
{ "msg_type": "BATTLE_START", "active_turn": "Player_2", "message": "All ships placed. Player 2 fires first." }
```

### 2.8 MOVE
```json
{
  "msg_type": "MOVE",
  "player_id": "Player_2",
  "payload": { "row": 4, "col": 7 },
  "timestamp": 1727000005
}
```

### 2.9 STATE_UPDATE
Broadcast to **both** clients. The shooter learns the result; the defender learns which of their cells was hit.
```json
{
  "msg_type": "STATE_UPDATE",
  "shooter": "Player_2",
  "row": 4,
  "col": 7,
  "last_move_result": "SUNK",
  "sunk_ship": "DESTROYER",
  "active_turn": "Player_1",
  "hits": { "Player_1": 3, "Player_2": 6 },
  "ships_remaining": { "Player_1": 5, "Player_2": 4 },
  "wins": { "Player_1": 0, "Player_2": 1 }
}
```
* `last_move_result`: `HIT`, `MISS`, or `SUNK`.
* `sunk_ship`: ship name when `SUNK`, otherwise `null`.
* `hits`: hits **scored by** each player this round. `wins`: session wins.
* `ships_remaining`: ships each player still has afloat.

### 2.10 GAME_OVER
```json
{
  "msg_type": "GAME_OVER",
  "winner": "Player_2",
  "reason": "ALL_SHIPS_SUNK",
  "final_hits": { "Player_1": 11, "Player_2": 17 },
  "wins": { "Player_1": 0, "Player_2": 1 }
}
```
* `reason`: `ALL_SHIPS_SUNK`, `FORFEIT` (opponent sent `DISCONNECT`), or `RECONNECT_TIMEOUT` (opponent dropped and did not return within the grace period).

### 2.11 ERROR
```json
{ "msg_type": "ERROR", "error_code": "NOT_YOUR_TURN", "message": "It is not your turn." }
```

| `error_code` | Meaning |
|---|---|
| `INVALID_MOVE` | Row/col outside 0-9, or cell already fired on |
| `NOT_YOUR_TURN` | MOVE from the non-active player |
| `INVALID_PLACEMENT` | Fleet out of bounds, overlapping, wrong ship set, or already submitted |
| `WRONG_PHASE` | Message not allowed in the current FSM state |
| `MALFORMED_MESSAGE` | Bad JSON, unknown `msg_type`, or missing fields |
| `SERVER_FULL` | A third client tried to connect (and its name matches no seat in the active round); connection is then closed |
| `NAME_TAKEN` | `CONNECT` in the lobby used a display name already in the room; connection is then closed by the client |

### 2.12 DISCONNECT
```json
{ "msg_type": "DISCONNECT", "player_id": "Player_1", "reason": "QUIT" }
```

---

### 2.13 PLAYER_DISCONNECTED
Sent to the remaining player when the opponent's socket drops mid-round.
```json
{
  "msg_type": "PLAYER_DISCONNECTED",
  "player": "Player_1",
  "player_name": "Austin",
  "status": "TEMPORARILY_DISCONNECTED",
  "grace_seconds": 60,
  "message": "Austin disconnected. Waiting 60 s for them to reconnect."
}
```

### 2.14 STATE_RESUME
Sent to **both** players when a held seat is reclaimed. It replaces `JOINED` for the returning player. Each copy is
personalised: a player receives their own fleet and, for the opponent's board, only the cells they fired at.
```json
{
  "msg_type": "STATE_RESUME",
  "assigned_role": "Player_1",
  "reconnected_player": "Player_1",
  "phase": "PLAYER_TURN",
  "opponent_name": "Sam",
  "opponent_connected": true,
  "my_ships": [ { "name": "CARRIER", "row": 0, "col": 0, "orientation": "H" }, "... 4 more" ],
  "opponent_ready": true,
  "my_shots": [ [0, 0, "HIT"], [5, 5, "MISS"] ],
  "opponent_shots": [ [9, 9, "MISS"] ],
  "active_turn": "Player_1",
  "hits": { "Player_1": 1, "Player_2": 0 },
  "ships_remaining": { "Player_1": 5, "Player_2": 5 },
  "wins": { "Player_1": 0, "Player_2": 0 },
  "message": "Austin reconnected. Resuming the match."
}
```
* `phase`: `PLACING_SHIPS` or `PLAYER_TURN`. `my_ships` is `null` if this player's fleet had not been accepted yet,
  in which case the client places its fleet again.
* `my_shots` / `opponent_shots`: `[row, col, "HIT" | "MISS"]` for every shot fired this round.
* A client that already sent a `MOVE` or `PLACE_SHIPS` the server has not answered yet does not prompt again; the
  pending reply follows the `STATE_RESUME` on the same stream.

---

## 3. Connection Termination & Lifecycle Management

### 3.1 Graceful Application Disconnection (forfeit)
A player who types `quit` sends `DISCONNECT`, then calls `sock.close()` (TCP FIN). During `PLACING_SHIPS` or battle
the server immediately ends the round: `GAME_OVER` with `reason: "FORFEIT"` goes to the remaining player.

### 3.2 Abrupt Drops (held seat)
Everything else that ends a connection mid-round is treated as a possibly temporary network problem:

| How it shows up in the server's handler thread | Typical cause |
|---|---|
| `recv()` returns `b""` (`EOFError`) | Client process killed or terminal closed (kernel sends FIN) |
| `ConnectionResetError` | Client Ctrl+C (the client deliberately closes with `SO_LINGER 0` to send RST), crash, or reset by a middlebox |
| `BrokenPipeError` / send failure in `_send_locked` | Peer vanished while the server was writing; the socket is shut down and the handler sees EOF |
| `TimeoutError` with errno `ETIMEDOUT` | Link silently dead: TCP keepalive (10 s idle, 5 s x 6 probes) or retransmission timer gave up |

The server catches all of these without crashing, marks the seat `TEMPORARILY_DISCONNECTED`, keeps the whole round in
memory (boards, fleets, shots, hits, ships remaining, active turn, session wins), sends `PLAYER_DISCONNECTED` to the
other player, and starts a grace timer (`server.py -g`, default **60 s**). While a seat is held the other player may
keep playing their own turn; messages to the absent player are skipped because `STATE_RESUME` will carry them.

### 3.3 Grace Expiry
If the seat is not reclaimed in time, the remaining player wins with `reason: "RECONNECT_TIMEOUT"`. If both players
are away when a timer expires, the round is abandoned with no winner. Either way the server goes through `CLEANUP`
back to `WAITING_FOR_PLAYERS`.

### 3.4 Reconnection Handshake
1. The player re-runs `client.py` with the same name: `python3 client.py -i server.reynolds.edu -p 8080 -n Austin`.
2. The client sends a normal `CONNECT`. During an active round the server looks the name up among the seated players
   **before** the `SERVER_FULL` check.
3. On a match the new socket replaces the old one in the seat (if the old socket still looks open, as with a
   half-open TCP connection, it is closed first), the grace timer is cancelled, and `STATE_RESUME` goes to both players.
4. A name that matches no seat still gets `SERVER_FULL`.

### 3.5 TCP 0-Byte EOF Detection
A clean remote close makes `recv()` return `b""`. `recv_exact` raises `EOFError`, and the handler treats it as a drop (3.2).
