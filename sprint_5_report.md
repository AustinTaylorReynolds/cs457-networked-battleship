# CS 457 Sprint 5 Report: Link Degradation, Stateful Reconnection & Retrospective

**Student:** Austin Reynolds
**Project:** Networked Battleship
**Server FQDN:** `server.reynolds.edu` → `192.168.20.100`
**Repository:** https://github.com/AustinTaylorReynolds/cs457-networked-battleship
**Date:** 2026-12-09

| Deliverable | File |
|-------------|------|
| Combined report (this file) | `sprint_5_report.md` |
| Wireshark degraded-link capture | [`sprint_5_degraded_network.pcap`](sprint_5_degraded_network.pcap) |
| Video walkthrough | <!-- TODO: sprint_5_video_walkthrough.mp4 or a streamable link --> |
| Final code | [`server.py`](server.py), [`client.py`](client.py), tests in [`tests/test_battleship.py`](tests/test_battleship.py) |
| Earlier-sprint documents | [`sprint_0_sow.md`](sprint_0_sow.md), [`sprint_1_protocol.md`](sprint_1_protocol.md), [`sprint_1_fsm.md`](sprint_1_fsm.md), [`sprint_2_concurrency.md`](sprint_2_concurrency.md), [`sprint_4_topology.yaml`](sprint_4_topology.yaml) |

Procedure followed: [`docs/sprint_5_runbook.md`](docs/sprint_5_runbook.md).

---

# Part A: Impairment & Stateful Reconnection Testing

## A.1 CML link condition parameters

The impairment is applied to the link **ar-R1 Gi0/3 ↔ ar-Server eth0** (Subnet C). Every game segment between
either client and the server crosses this link, so both players' TCP connections are degraded.

| Parameter | Required | Configured |
|-----------|----------|------------|
| Latency | 100-250 ms RTT | <!-- TODO e.g. 100 ms --> |
| Jitter | 20 ms | <!-- TODO 20 ms --> |
| Packet loss | 5-10 % | <!-- TODO e.g. 7 % --> |

![CML link conditioning on Gi0/3](docs/sprint_5_screenshots/cml_link_condition.png)

**Verification from ar-Client1** (baseline from the Sprint 4 report: 3.7-8.7 ms RTT, 0 % loss):

```text
<!-- TODO: paste `ping -4 -c 20 192.168.20.100` summary under impairment -->
```

## A.2 Wireshark link degradation analysis (`sprint_5_degraded_network.pcap`)

**Capture point:** CML packet capture on ar-R1 Gi0/3 ↔ ar-Server eth0 (the impaired link)
**Traffic:** a full game between ar-Client1 and ar-Client2 (`client.py --autoplay --delay 0.2`), TCP port 8080
**Base filter:** `tcp.port == 8080`

| Metric | Wireshark filter | Count / value |
|--------|------------------|---------------|
| Game frames (both connections) | `tcp.port == 8080` | <!-- TODO --> |
| Retransmissions | `tcp.analysis.retransmission` | <!-- TODO --> |
| Duplicate ACKs | `tcp.analysis.duplicate_ack` | <!-- TODO --> |
| Out-of-order segments | `tcp.analysis.out_of_order` | <!-- TODO --> |
| ACK RTT (min / median / max) | `tcp.analysis.ack_rtt` | <!-- TODO --> |

### A.2.1 TCP retransmissions

![Retransmissions](docs/sprint_5_screenshots/wireshark_retransmissions.png)

<!-- TODO: name one example frame, e.g. "Frame 412 retransmits the STATE_UPDATE first sent in frame 405, after an RTO of ~xxx ms". -->

When link conditioning drops a game segment (a `MOVE` from a client or a `STATE_UPDATE` from the server), its ACK
never comes back. The sender's retransmission timer (RTO) expires, and the kernel sends the same bytes again with the
same sequence number. Wireshark flags that copy as `[TCP Retransmission]`. Most game messages here are a single small
segment with nothing queued behind it, so there is no stream of later segments to trigger three duplicate ACKs. The
recovery is therefore usually an **RTO retransmission**, not a fast retransmit. With RTT around 100-250 ms, Linux's
RTO is at least 200 ms, which is why a lost shot shows up in play as a pause of a fraction of a second, not an error.
Wireshark also labels some copies **spurious retransmissions**. In those cases the data arrived but its *ACK* was
lost, so the sender re-sent bytes the receiver already had.

### A.2.2 Duplicate ACKs and out-of-order segments

![Duplicate ACKs](docs/sprint_5_screenshots/wireshark_dup_acks.png)

<!-- TODO: name one example, e.g. "Frames 230/231: the server's GAME_OVER arrives before the lost STATE_UPDATE..." -->

A duplicate ACK is an ACK carrying the same acknowledgement number as the previous one. It appears in two
situations in this trace:

1. **Gap in the stream.** The server sometimes sends two frames back to back, for example `STATE_UPDATE` then
   `GAME_OVER`, `PLACEMENT_OK` then `BATTLE_START`, or `JOINED` then `GAME_START`. If the first segment is dropped,
   the second arrives with a sequence number beyond what the client expects. Wireshark marks it **out-of-order** or
   *previous segment not captured*, and the client answers with a duplicate ACK that re-requests the missing bytes.
2. **Retransmitted data that already arrived.** After a spurious retransmission (A.2.1) the receiver discards the
   copy and repeats its last ACK, which Wireshark shows as `[TCP Dup ACK n#1]`.

TCP buffers out-of-order data and only delivers bytes to `recv()` in order. So `recv_exact` never sees a gap, and
the 4-byte length prefix framing stays aligned with no application-level resequencing.

### A.2.3 Timeouts and RTT delays

![ACK RTT and delta times](docs/sprint_5_screenshots/wireshark_rtt.png)

<!-- TODO: quote two or three concrete values, e.g. "MOVE frame 300 → ACK frame 302: 0.231 s". -->

With *View → Time Display Format → Seconds Since Previous Displayed Packet* and the `tcp.analysis.ack_rtt` column,
every request/acknowledgement pair is separated by the configured latency plus jitter (≥ 100 ms) instead of the
4-8 ms measured in Sprint 4. A `MOVE` → `STATE_UPDATE` exchange costs one full RTT before the opponent's screen
updates. When a segment is lost, an additional RTO (≥ 200 ms) is added, and those frames have the largest delta times
in the trace. No connection ever reached a hard timeout: TCP's retransmissions recovered every loss, so the game
completed with both boards consistent.

### A.2.4 What the application sees

| Network event | Effect on the game | Why |
|---------------|--------------------|-----|
| Latency + jitter | Each move takes ~1 RTT longer to appear | Request/response protocol, one round trip per shot |
| Lost segment | Extra pause of ≥ 1 RTO, no error | TCP retransmits and delivers in order |
| Out-of-order arrival | Nothing visible | Kernel reorders before `recv()` |
| Link down long enough to fail keepalive, or client crash / Ctrl+C | Seat held, opponent notified, resume on rejoin | Section A.3 |

Server sends are bounded by a 5 s socket timeout and run inside the state lock. Even under 10 % loss, game frames
(< 2 KB) fit in the socket send buffer, so `sendall` returns immediately and a lossy link never blocks the other
player.

## A.3 Stateful disconnect & reconnect recovery

### How it works

| Requirement | Implementation |
|-------------|----------------|
| Survive `ConnectionResetError` / `BrokenPipeError` without crashing | Each client's handler thread catches `EOFError`, every `OSError` subclass (reset, broken pipe, keepalive `ETIMEDOUT`) and any unexpected exception, then calls `handle_disconnect` (`server.py`). Sends that fail inside `_send_locked` shut the socket down, so the same path runs. |
| Mark `TEMPORARILY_DISCONNECTED` and keep state for a grace period | `_hold_seat_locked` closes the socket, records `away[role] = deadline` (60 s, `server.py -g` to change), logs the preserved phase, turn, fleets, hits, ships remaining and wins, and sends `PLAYER_DISCONNECTED` to the other player. Boards, fleets, shots, scores and `active_turn` are not touched. |
| Grace timer | A daemon watcher thread logs a countdown every 10 s. On expiry it takes the lock and ends the round with `GAME_OVER reason=RECONNECT_TIMEOUT` (or abandons it if both players are gone). |
| Re-connection handshake | The player re-runs `client.py -n <same name>`. During an active round, the server matches the `CONNECT` name to a seat before the `SERVER_FULL` check, swaps the new socket into the seat and cancels the timer. A half-open old socket, if any, is closed. |
| `STATE_RESUME` to both clients | A personalised snapshot for each player: own fleet, all shots fired by each side with HIT/MISS, hits, ships remaining, session wins, phase and active turn. The client rebuilds both grids from it and re-prompts only if it is its turn and it has no move already in flight. |
| Quit vs. drop | Typing `quit` sends `DISCONNECT`, an immediate forfeit. Ctrl+C makes the client close with `SO_LINGER 0`, so the server sees a TCP RST (`ConnectionResetError`), the same as a crash or a reset link. |

Protocol details: [`sprint_1_protocol.md`](sprint_1_protocol.md) §2.13, §2.14 and §3. FSM:
[`sprint_1_fsm.md`](sprint_1_fsm.md). Locking: [`sprint_2_concurrency.md`](sprint_2_concurrency.md) §7.

### A.3.1 CML run under impairment

<!-- TODO: paste the three consoles from runbook step 5. Keep at least the lines listed under each block. -->

**ar-Server**: abrupt disconnect, state preserved, grace countdown, reconnect, resume:
```text
<!-- TODO: lines with "caught ConnectionResetError", "-> TEMPORARILY_DISCONNECTED", "State preserved in memory",
"Holding Player_1's seat: .. s left", "RECONNECT: 'Austin' matched held seat", "Sending STATE_RESUME" -->
```

**ar-Client1**: Ctrl+C, then re-run with the same name:
```text
<!-- TODO: "[Ctrl+C] Dropping the connection abruptly (TCP RST)", the rejoin command,
then "Resolved server.reynolds.edu -> 192.168.20.100", "=== STATE_RESUME: rejoined as Player_1 vs Sam ===",
"Restored: ...", the redrawn boards and score line, "*** YOUR TURN ***" -->
```

**ar-Client2**: notified, then resumed:
```text
<!-- TODO: "lost their connection: TEMPORARILY_DISCONNECTED", "Game state is held for 60 s",
"Austin reconnected. Resuming the match." and the matching score line -->
```

**Result:** <!-- TODO: one sentence, e.g. "Hits 3/2, ships afloat 5/4 and turn = Player_1 were identical before the drop and after STATE_RESUME." -->

### A.3.2 Supporting run: localhost, two autoplay clients

The same build was run on the development machine (Windows, so the reset error reads `WinError 10054` rather than
Linux's `[Errno 104] Connection reset by peer`). Alice's client process was killed mid-battle and relaunched with the
same name 12 s later. The game then played to completion: Alice won 17-16 on hits and the session-wins table recorded it.

Server:
```text
20:54:43 [INFO] Player_2 fires (3,2): MISS
20:54:43 [WARNING] Player_2 'Alice'@127.0.0.1:62648 caught ConnectionResetError: [WinError 10054] An existing connection was forcibly closed by the remote host
20:54:43 [INFO] Player_2 'Alice'@127.0.0.1:62648 disconnected in state PLAYER_TURN (ConnectionResetError: [WinError 10054] An existing connection was forcibly closed by the remote host)
20:54:43 [WARNING] Player_2 'Alice'@127.0.0.1:62648 -> TEMPORARILY_DISCONNECTED (ConnectionResetError: [WinError 10054] An existing connection was forcibly closed by the remote host)
20:54:43 [INFO] State preserved in memory for 60s: phase=PLAYER_TURN turn=Player_1 fleets_placed=['Player_1', 'Player_2'] hits={'Player_1': 1, 'Player_2': 1} ships_remaining={'Player_1': 5, 'Player_2': 5} wins={'Player_1': 0, 'Player_2': 0}
20:54:44 [INFO] Player_1 fires (5,2): HIT
20:54:53 [INFO] Holding Player_2's seat: 50 s left to reconnect
20:54:56 [INFO] Connection from 127.0.0.1:62649
20:54:56 [INFO] RECONNECT: 'Alice' matched held seat Player_2 after 12.1 s; new socket 127.0.0.1:62649 attached
20:54:56 [INFO] Sending STATE_RESUME to both players: phase=PLAYER_TURN turn=Player_2 hits={'Player_1': 2, 'Player_2': 1} ships_remaining={'Player_1': 5, 'Player_2': 5}
20:54:56 [INFO] Player_2 fires (4,6): MISS
```

Bob (the player who stayed). Note that Bob's own turn was allowed to complete while Alice was away:
```text
[SERVER] Alice (Player_2) lost their connection: TEMPORARILY_DISCONNECTED.
[SERVER] Game state is held for 60 s while they reconnect...

You fired at (5,2): HIT!
  Hits: you 2 | Alice 1   Ships afloat: you 5 | Alice 5   Session wins: you 0 | Alice 0
...
... Waiting for Alice (Player_2) to fire ...

[SERVER] Alice reconnected. Resuming the match.
  Hits: you 2 | Alice 1   Ships afloat: you 5 | Alice 5   Session wins: you 0 | Alice 0
```

Alice after relaunching:
```text
Resolved localhost -> 127.0.0.1

=== STATE_RESUME: rejoined as Player_2 vs Bob (phase PLAYER_TURN) ===
Restored: 7 shots fired, 8 shots received, turn = Player_2
  Hits: you 1 | Bob 2   Ships afloat: you 5 | Bob 5   Session wins: you 0 | Bob 0
          YOUR FLEET                 Bob's WATERS
    0 1 2 3 4 5 6 7 8 9        0 1 2 3 4 5 6 7 8 9
  0 ~ ~ ~ ~ ~ ~ ~ ~ ~ ~      0 ~ ~ ~ ~ ~ o ~ ~ ~ ~
  1 ~ ~ X ~ ~ ~ ~ ~ ~ o      1 ~ ~ ~ ~ ~ ~ ~ ~ ~ ~
  2 ~ ~ # ~ ~ # # # # ~      2 ~ ~ ~ ~ ~ ~ ~ ~ ~ ~
  3 ~ ~ # ~ # ~ ~ ~ o ~      3 ~ ~ o ~ o ~ ~ o ~ ~
  4 ~ ~ # ~ # ~ ~ ~ ~ ~      4 ~ ~ ~ o ~ ~ ~ ~ ~ ~
  5 ~ ~ X ~ # ~ ~ ~ ~ ~      5 ~ ~ ~ ~ ~ ~ ~ ~ ~ ~
  6 o # ~ ~ ~ ~ ~ ~ ~ o      6 ~ ~ ~ ~ ~ X ~ ~ ~ ~
  7 ~ # ~ ~ ~ o ~ ~ ~ ~      7 ~ ~ ~ ~ ~ ~ ~ ~ ~ ~
  8 ~ # # ~ ~ ~ ~ ~ ~ ~      8 ~ ~ ~ o ~ ~ ~ ~ ~ ~
  9 ~ ~ # ~ ~ ~ o ~ ~ ~      9 ~ ~ ~ ~ ~ ~ ~ ~ ~ ~
    (# ship  X hit  o miss  ~ water)

*** YOUR TURN ***
...
=== GAME OVER ===
YOU WIN!
Final hits : you 17 | Bob 16
Session wins: you 1 | Bob 0
```

The scores in Alice's resumed view (`you 1 | Bob 2`) are the mirror of Bob's (`you 2 | Alice 1`). Both include the
shot Bob fired while Alice was away, so no state was lost or duplicated.

### A.3.3 Automated tests

`python3 -m unittest discover -s tests -v` runs 56 tests over real localhost sockets. All pass. The Sprint 5
additions are:

| Test | Proves |
|------|--------|
| `ReconnectTests.test_drop_holds_state_and_notifies_opponent` | RST mid-battle → `PLAYER_DISCONNECTED`, FSM still `PLAYER_TURN`, hits/shots/turn intact in memory |
| `ReconnectTests.test_reconnect_resumes_board_scores_and_turn` | Same-name `CONNECT` → `STATE_RESUME` to both with exact fleet, shots, hits and turn; the next `MOVE` on the new socket works |
| `ReconnectTests.test_reconnect_during_placement_keeps_submitted_fleet` | Drop during `PLACING_SHIPS` keeps the accepted fleet; battle starts normally afterwards |
| `ReconnectTests.test_opponent_can_fire_while_player_is_away` | The remaining player's shot is applied and appears in the returning player's `STATE_RESUME` |
| `ReconnectTests.test_unknown_name_cannot_take_a_held_seat` | A stranger gets `SERVER_FULL`; the seat stays held |
| `ReconnectTests.test_rejoin_replaces_a_half_open_connection` | Rejoining while the old socket still looks open closes the old one, with no forfeit |
| `ReconnectTests.test_grace_countdown_survives_repeat_drops` | A second drop gets a fresh timer; the stale watcher cannot end the round |
| `ReconnectTests.test_duplicate_name_rejected_in_lobby` | `NAME_TAKEN` keeps names unique, so a name maps to one seat |
| `ForfeitTests.*_times_out` (3 tests) | No rejoin within the grace period → `GAME_OVER reason=RECONNECT_TIMEOUT`, then lobby reset |
| `ForfeitTests.test_disconnect_message_during_battle_forfeits_at_once` | An explicit `DISCONNECT` is still an immediate `FORFEIT` |
| `ClientReconnectTests.test_real_client_rejoins_held_seat_and_keeps_playing` | A real `client.py` process rejoins a held seat, redraws, fires, then quits |
| `ClientReconnectTests` (3 unit tests) | Grid rebuild from `STATE_RESUME`; no double prompt while a move is in flight; fleet re-sent if it never reached the server |

---

# Part B: Architectural Choices & Project Retrospective

## B.1 Concurrency model: threads vs. selectors

**Choice: one `threading.Thread` per client, plus the accept loop on the main thread, and one global
`threading.Lock` (`state_lock`) around all game state.** It was chosen in Sprint 2 and kept to the end. Sprint 5 added
one short-lived daemon thread per held seat (the grace watcher).

### Why threads fit this game

* **Blocking framing code stays simple.** The protocol is a 4-byte length prefix followed by JSON. With a thread per
  socket, `recv_exact(sock, 4)` then `recv_exact(sock, n)` is a plain loop. With `selectors`, each socket would need
  its own reassembly buffer and a partial-frame state machine, because a readiness event may deliver half a header.
  Sprint 5's lossy link makes partial reads more likely, and the threaded code handles them with no extra logic.
* **The concurrency need is tiny and fixed.** One room holds two players plus at most a rejected third socket. The
  usual cost of threads (memory per thread stack, scheduler overhead) is negligible at three or four threads.
* **Disconnects map naturally to control flow.** Every way a connection can end (EOF, `ConnectionResetError`,
  `BrokenPipeError`, keepalive `ETIMEDOUT`) surfaces as an exception in exactly one thread, and its `finally` block
  calls `handle_disconnect`. That made the Sprint 5 change local: one function decides between hold, forfeit and
  cleanup.
* **The GIL is not a bottleneck.** The server spends almost all of its time blocked in `recv`, which releases the GIL.

### Trade-offs evaluated

| Concern | Threads (chosen) | `selectors` event loop |
|---------|------------------|------------------------|
| Resource overhead | One OS thread + stack per client. Trivial at 2-4, poor at thousands | One thread total; scales to many sockets |
| Context switching | Kernel switches between blocked threads; happens a few times per move | None. Callbacks run in one thread |
| Partial frames | Free: `recv_exact` blocks until complete | Must buffer per socket and resume parsing |
| Synchronization | Needs a mutex. One lock, acquire → validate → mutate → broadcast → release, `_locked` helper suffix, never hold it across `recv` | No lock needed (single thread), but no handler may ever block |
| State isolation | Per-thread locals (buffers, parsed message) are private; shared state is one object behind one lock | Everything is shared, but only one callback runs at a time |
| Ordering of broadcasts | Guaranteed by sending while the lock is held | Guaranteed by single-threaded execution |
| Timers (grace period) | Extra watcher thread, decision made under the lock with a deadline token | `select` timeout or a timer heap in the loop |
| Failure blast radius | An unexpected exception kills one handler; it is logged and the seat handled | An uncaught exception can stop the whole loop |
| Scalability | Fine for one room; many rooms would need a thread pool or async | Better choice for a lobby server with many rooms |

**Why one lock and not one per room or per player:** there is only one room. A single lock removes any
lock-ordering deadlock and makes each message an atomic transaction over the whole game. The cost is that the two
players' messages are serialized, which costs nothing here: a move takes microseconds to process, and network RTT
dominates. A `queue.Queue` with a single game-logic thread was also considered. It gives the same serialization but
adds a hop and still needs a way to send replies. The lock was simpler.

**What Sprint 5 changed in the model:** nothing structural. The grace watcher sleeps on `Event.wait()` outside the
lock and makes its decision inside the lock using the seat's deadline as a token. A reconnect or second drop
invalidates the token, so there is no timer-cancellation race. When a reconnect replaces a socket, the old handler
thread sees its `Connection` is no longer the seat's and exits without affecting the game.

## B.2 Library choices & rationale

Only the Python standard library is used. Nothing needs to be installed on the CML Alpine nodes beyond `python3`.

| Library | Used in | Why it was chosen / what it does for the protocol |
|---------|---------|---------------------------------------------------|
| `socket` | server, client | TCP sockets (`AF_INET`, `SOCK_STREAM`), `TCP_NODELAY` so small game frames are not delayed by Nagle, `SO_KEEPALIVE` + `TCP_KEEPIDLE/INTVL/CNT` to detect silent link loss, `SO_LINGER 0` for the client's abrupt-drop path, `gethostbyname` for the DNS lookup of `server.reynolds.edu` |
| `struct` | server, client | Packs/unpacks the 4-byte big-endian length prefix (`!I`) that frames every JSON message |
| `json` | server, client | Human-readable, self-describing message bodies (`msg_type` + fields) that are easy to read in Wireshark's *Follow TCP Stream* |
| `threading` | server | `Thread` per client and per grace watcher, `Lock` for shared state, `Event` for shutdown and interruptible waits |
| `argparse` | server, client | Required `-h`, `-p`, `-i` flags with validation (port range, non-empty hostname, grace 1-3600 s) and exit code 2 on bad input |
| `logging` | server | Timestamped, levelled console log: the evidence for the disconnect, state-preservation and resume lines in Part A |
| `enum` | server | `State` enum mirrors the FSM document one-to-one |
| `time` | server, client | `monotonic()` for the CONNECT deadline and grace deadlines (immune to wall-clock changes); message timestamps |
| `random` | server, client | Server picks who fires first; client `auto` fleet placement and `--autoplay` targets |
| `sys` | server, client | Exit codes (0 normal, 1 DNS/connect/lost connection, 130 Ctrl+C) and `stdin.isatty()` for scripted input |
| `shlex` | client | Quotes the printed rejoin command safely if a display name contains spaces |
| `selectors` / `select` | *not used* | Evaluated in Sprint 2 and B.1. Rejected because thread-per-client keeps the blocking `recv_exact` framing |
| `unittest`, `unittest.mock`, `subprocess`, `concurrent.futures`, `io`, `contextlib`, `pathlib` | tests | Real-socket integration tests, real `client.py` subprocesses, patched DNS and `input()` |

## B.3 Project retrospective

### What went right

* **Writing the protocol down first.** The length-prefixed JSON blueprint from Sprint 1 never needed a framing change.
  The degraded link in Sprint 5 needs none either: TCP handles loss and reordering, and `recv_exact` handles partial
  reads.
* **One authoritative server with a "dumb" client.** The client only draws what the server sends. Reconnection
  therefore reduced to "send the server's snapshot again", and both screens are guaranteed to agree after
  `STATE_RESUME`.
* **The single-lock discipline.** Acquire → validate → mutate → broadcast → release, plus the `_locked` naming rule,
  meant the Sprint 5 reconnect logic slotted in without any new locks or deadlock analysis. The concurrent-move
  stress test from Sprint 3 still passes.
* **Real-socket tests.** Testing over localhost TCP, including RST via `SO_LINGER 0` and real client subprocesses,
  caught bugs that unit tests on functions would not have caught.
* **CML deployment.** One router with connected routes, DHCP pools and an `ip host` record was simple to verify
  (`show ip route`, `show ip dhcp binding`, `show hosts`). The client resolves the server by name
  across subnets with no code changes from the localhost version.

### What could be improved

* **Disconnect semantics were designed too early.** Sprints 0-3 defined *any* disconnect as a forfeit. Sprint 5
  reversed that, which meant revising the SOW, protocol, FSM and concurrency documents, and rewriting the forfeit tests
  that had asserted the old behaviour. Distinguishing "quit" from "connection lost" from the start would have avoided
  that churn.
* **Brittle tests during Sprint 3.** Sprint 3 needed follow-up commits to repair tests broken by output and behaviour changes. Tests that
  assert on exact console text are fragile, and asserting on protocol messages instead held up better.
* **Identity is a display name.** Reconnection matches the name in `CONNECT`, as the assignment describes, so anyone
  who knows a player's name can claim the seat while it is held. A random session token issued in `JOINED` and
  presented on reconnect would close that hole.
* **The client is single-threaded.** While a player is typing at the move prompt, the client is not reading the
  socket, so a `PLAYER_DISCONNECTED` notice only appears after they fire. A reader thread feeding a queue (or
  `selectors` on stdin + socket on Linux) would show notifications immediately.
* **Manual rejoin.** The player has to re-run `client.py`. The client could retry automatically with backoff for
  the length of the grace period, which would make short Wi-Fi-style drops invisible.
* **One room per server.** A second pair of players gets `SERVER_FULL`. Supporting many rooms would mean a room
  object per game and probably a move to `selectors`/`asyncio` (see B.1).
* **CML friction.** A lot of Sprint 4 time went to environment issues, not code: IOS hiding default commands from `show run`,
  Alpine's `nslookup` asking for an AAAA record that R1 does not have (fixed with `-4` / `-type=A`), and campus
  blocking outbound DNS for `apk`. A shorter checklist up front would have saved time.

---

## Acceptance checklist

- [ ] Video walkthrough (≤ 10 min, own voice, 1080p H.264/AAC): <!-- TODO link -->
- [ ] Video: ~5 min network (topology, packet flow, R1 roles, DHCP/DNS, Wireshark) + ~5 min gameplay (concurrency, disconnect/reconnect)
- [x] Server preserves board, scores and turn order on an abrupt disconnect: §A.3, tests §A.3.3
- [x] Reconnecting client re-attaches and resumes without state loss: §A.3.2, tests §A.3.3
- [ ] `sprint_5_degraded_network.pcap` + annotated screenshots of retransmissions, dup ACKs, RTT delays: §A.2
- [x] Combined report with Part A and Part B: this file
- [x] Deliverable #6 package: `README.md`, `client.py`, `server.py`, `sprint_0_sow.md`, `sprint_1_protocol.md`, `sprint_1_fsm.md`, `sprint_2_concurrency.md`, `sprint_4_topology.yaml`
- [ ] Pushed to the public repository and URL submitted on Canvas
