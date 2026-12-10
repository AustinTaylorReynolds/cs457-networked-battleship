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
| Video walkthrough (7:20, 1920x1080, H.264/AAC) | [`sprint_5_video_walkthrough.mp4`](sprint_5_video_walkthrough.mp4) |
| Final code | [`server.py`](server.py), [`client.py`](client.py), tests in [`tests/test_battleship.py`](tests/test_battleship.py) |
| Earlier-sprint documents | [`sprint_0_sow.md`](sprint_0_sow.md), [`sprint_1_protocol.md`](sprint_1_protocol.md), [`sprint_1_fsm.md`](sprint_1_fsm.md), [`sprint_2_concurrency.md`](sprint_2_concurrency.md), [`sprint_4_topology.yaml`](sprint_4_topology.yaml) |

Procedure followed: [`docs/sprint_5_runbook.md`](docs/sprint_5_runbook.md) and [`docs/sprint_5_checklist.md`](docs/sprint_5_checklist.md).

**Executive Summary:**
This sprint tests the Battleship application under an impaired network and adds stateful reconnection. In Cisco
Modeling Labs (CML), the R1 ↔ Game Server link was conditioned with 100 ms latency, 20 ms jitter and 7 % packet loss.
A full game was captured on that link and analysed in Wireshark for TCP retransmissions, duplicate ACKs and
round-trip delay. The server was changed so that a client which drops mid-game (Ctrl+C, crash, closed terminal or
dead link) is marked `TEMPORARILY_DISCONNECTED`, its game state is held for 60 s, and the player can rejoin with the
same name and receive a `STATE_RESUME` snapshot with no loss of board, score or turn.

**Topology:**

![CML topology](docs/sprint_4_screenshots/topology.png)

| Subnet | Network | R1 interface | Host | Addressing |
|--------|---------|--------------|------|------------|
| A | `192.168.10.0/24` | Gi0/1 `192.168.10.1` | ar-Client1 (Player 1) | DHCP `CLIENT1_POOL` |
| B | `192.168.11.0/24` | Gi0/2 `192.168.11.1` | ar-Client2 (Player 2) | DHCP `CLIENT2_POOL` |
| C | `192.168.20.0/24` | Gi0/3 `192.168.20.1` | ar-Server | Static `192.168.20.100`, **impaired link** |

R1 is the default gateway for all three subnets, the DHCP server for A and B, and the DNS server for
`server.reynolds.edu`. Topology and configuration are unchanged from Sprint 4 ([`sprint_4_topology.yaml`](sprint_4_topology.yaml)).

---

# Part A: Impairment & Stateful Reconnection Testing

## A.1 CML link condition parameters

1. **Which link was impaired, and with what parameters?**
   The link **ar-R1 GigabitEthernet0/3 ↔ ar-Server eth0** (Subnet C) was conditioned in the CML link panel
   (Link Condition → Enable → Apply). Every game segment between either client and the server crosses this link,
   so both players' TCP connections are degraded by one setting.

   | Parameter | Required | Configured |
   |-----------|----------|------------|
   | Latency | 100-250 ms RTT | 100 ms |
   | Jitter | 20 ms | 20 ms |
   | Packet loss | 5-10 % | 7 % |
   | Bandwidth | n/a | 0 (unlimited) |

   ![CML link conditioning on Gi0/3](docs/sprint_5_screenshots/cml_link_condition.png)

2. **How was the impairment verified?**
   `ping -4 -c 20 192.168.20.100` from ar-Client1. In Sprint 4 the same ping measured 3.7-8.7 ms RTT with 0 % loss.
   Under impairment the RTT rose to 166-232 ms (average 205 ms, inside the required 100-250 ms) with 10 % loss
   (2 of 20 echoes). The configured 100 ms is applied in each direction, so a round trip crosses it twice, and
   the 20 ms jitter gives the visible spread. Loss also compounds per direction: a 7 % chance on the request plus a
   7 % chance on the reply is about 13.5 % per round trip, so losing 2 of 20 pings is in line with the setting.

   ```text
   ar-Client1:~/cs457-networked-battleship$ ping -4 -c 20 192.168.20.100
   PING 192.168.20.100 (192.168.20.100): 56 data bytes
   64 bytes from 192.168.20.100: seq=0 ttl=42 time=223.524 ms
   64 bytes from 192.168.20.100: seq=1 ttl=42 time=212.994 ms
   64 bytes from 192.168.20.100: seq=2 ttl=42 time=198.618 ms
   64 bytes from 192.168.20.100: seq=3 ttl=42 time=232.454 ms
   64 bytes from 192.168.20.100: seq=5 ttl=42 time=166.120 ms
   64 bytes from 192.168.20.100: seq=6 ttl=42 time=215.263 ms
   64 bytes from 192.168.20.100: seq=7 ttl=42 time=230.972 ms
   64 bytes from 192.168.20.100: seq=8 ttl=42 time=190.333 ms
   64 bytes from 192.168.20.100: seq=9 ttl=42 time=204.240 ms
   64 bytes from 192.168.20.100: seq=10 ttl=42 time=203.504 ms
   64 bytes from 192.168.20.100: seq=11 ttl=42 time=222.308 ms
   64 bytes from 192.168.20.100: seq=12 ttl=42 time=172.305 ms
   64 bytes from 192.168.20.100: seq=13 ttl=42 time=210.175 ms
   64 bytes from 192.168.20.100: seq=14 ttl=42 time=197.102 ms
   64 bytes from 192.168.20.100: seq=16 ttl=42 time=181.966 ms
   64 bytes from 192.168.20.100: seq=17 ttl=42 time=199.129 ms
   64 bytes from 192.168.20.100: seq=18 ttl=42 time=210.357 ms
   64 bytes from 192.168.20.100: seq=19 ttl=42 time=221.212 ms

   --- 192.168.20.100 ping statistics ---
   20 packets transmitted, 18 packets received, 10% packet loss
   round-trip min/avg/max = 166.120/205.143/232.454 ms
   ```
   (seq 4 and seq 15 are missing: those echoes or their replies were dropped.)

## A.2 Wireshark link degradation analysis (`sprint_5_degraded_network.pcap`)

**Capture point:** CML packet capture on ar-R1 Gi0/3 ↔ ar-Server eth0 (the impaired link)
**Traffic:** a full game between ar-Client1 and ar-Client2 (`client.py --autoplay --delay 0.2`), TCP port 8080,
including two Ctrl+C disconnects and rejoins by Client 1 (client ports 60622 → 59174 → 49196)
**Base filter:** `tcp.port == 8080`

| Metric | Wireshark filter (with `tcp.port == 8080 &&`) | Count / value |
|--------|-----------------------------------------------|---------------|
| Frames in capture | none (no filter) | 1129 |
| Game frames (both connections) | none | 1091 (96.6 % of the capture) |
| Retransmissions (incl. spurious) | `tcp.analysis.retransmission` | 40 |
| of which spurious | `tcp.analysis.spurious_retransmission` | 15 |
| Fast retransmissions | `tcp.analysis.fast_retransmission` | 0 |
| Previous segment not captured | `tcp.analysis.lost_segment` | 9 |
| Duplicate ACKs | `tcp.analysis.duplicate_ack` | 28 |
| Out-of-order segments | `tcp.analysis.out_of_order` | 7 |
| Segments with an ACK RTT | `tcp.analysis.ack_rtt` | 615 |
| ACK RTT at the capture point, 403 plain ACKs | `tcp.analysis.ack_rtt && tcp.len==0` | min 0.081 s, median 0.106 s, max 0.852 s |
| Handshake iRTT (end-to-end) | `tcp.analysis.initial_rtt` | 0.188-0.200 s (ping: 0.205 s average) |
| TCP resets | `tcp.flags.reset == 1` | 2 (both from Ctrl+C, see question 6) |

3. **Locate a TCP retransmission. Which segment was re-sent, and why?**
   In Frame 203, the server (192.168.20.100:8080) re-sends to Client 2 (192.168.11.2:60296) the 280-byte segment
   first transmitted in Frame 199 (`Seq=9872`, `[TCP Retransmission]`). The bytes pane shows it carries a
   `STATE_UPDATE` (`"shooter": "Player_2", "row": 7, "col": 1, "last_move_result": "MISS"`). The
   *[SEQ/ACK analysis]* pane reports **"The RTO for this segment was: 431.430 ms"** and **"RTO based on delta from
   frame: 199"**.

   ![Retransmissions](docs/sprint_5_screenshots/wireshark_retransmissions.png)

   Client 2's next ACK (Frame 206, `Ack=10152 SLE=9872 SRE=10152`) is a D-SACK: it reports that the bytes of Frame
   203 had already arrived. The original segment got through; Client 2's ACK for it was the packet lost on the
   impaired link. The server cannot tell a lost segment from a lost ACK, so when no ACK arrived within the RTO
   (431 ms, roughly twice the ~200 ms end-to-end RTT), the kernel re-sent the same bytes with the same sequence number.

   Most game messages are a single small segment with nothing queued behind it, so there are no later segments to
   trigger three duplicate ACKs. The recovery is therefore an **RTO retransmission**, not a fast retransmit (the capture has 0 fast
   retransmissions),
   which is why a lost shot shows up in play as a pause of a few hundred milliseconds, not an error. Wireshark marks
   some of the 40 retransmissions **spurious** (e.g. Frames 55, 136, 265). There it saw the ACK for the original
   pass the capture point before the copy was sent.

4. **Locate a duplicate ACK (or out-of-order segment). What caused it?**
   The trace shows both causes of duplicate ACKs.

   *Retransmitted data that already arrived.* Frame 139 is `[TCP Dup ACK 135#1]` from Client 2. It repeats the
   acknowledgement number `Ack=6513` from Frame 135, and the details pane shows **"This is an ACK to the segment in
   frame: 136"**. Frame 136 is a spurious retransmission of bytes 6233-6513, which Client 2 already had. Client 2
   discards the copy and repeats its last ACK, adding a D-SACK block (`SLE=6233 SRE=6513`) to report the
   duplicate.

   ![Duplicate ACKs](docs/sprint_5_screenshots/wireshark_dup_acks.png)

   *Gap in the stream.* Frames 335-340 come just after Client 1's second rejoin. The server sends `STATE_RESUME` to
   both players. It is the one message large enough to need two segments (1448 bytes + ~160 bytes). The first
   1448-byte segment to each client is lost:
   * Frames 335 and 336 (the second halves) arrive first and are flagged **"TCP Previous segment not captured"**.
   * Frames 339 and 340 are the clients' duplicate ACKs (`Dup ACK 327#1`, `Dup ACK 332#1`). They keep acknowledging
     the last in-order byte, and their SACK blocks (`SLE=17974 SRE=18136`, `SLE=1449 SRE=1608`) tell the server
     exactly which later bytes already arrived.
   * The server re-sends the missing first halves: Frame 337 `[TCP Retransmission]` and Frame 338
     `[TCP Out-Of-Order]`.

   ![Gap, out-of-order and dup ACKs during STATE_RESUME](docs/sprint_5_screenshots/wireshark_reconnect_gap.png)

   TCP buffers out-of-order data and delivers bytes to `recv()` only in order. So `recv_exact` never sees a gap, and
   the 4-byte length prefix framing stays aligned. Both players received a complete `STATE_RESUME` despite losing
   half of it on the wire.

5. **What do the timestamps show about delay and timeouts?**
   The TCP handshakes show an initial RTT (iRTT) of 188-200 ms, which matches the 205 ms average ping in A.1. In
   Sprint 4 the same path measured 4-8 ms. With the `tcp.analysis.ack_rtt` column added, plain ACKs cluster at
   0.09-0.12 s. For example, Frame 120 (the server's SYN-ACK) acknowledges Frame 119 after 101.165 ms, and Frame 139
   acknowledges after 112.437 ms. These per-segment values are about half the end-to-end figure because Wireshark
   measures from the capture point, on the impaired link itself, so they include only part of the added delay. The
   longest waits sit next to losses, where the 431 ms RTO in question 3 is added on top of the RTT.

   ![ACK RTT and delta times](docs/sprint_5_screenshots/wireshark_rtt.png)

   A `MOVE` → `STATE_UPDATE` exchange therefore costs at least one ~200 ms round trip, plus an RTO whenever a
   segment or its ACK is lost. Larger RTT values on `[PSH, ACK]` rows (0.3-0.5 s) are not network delay. Those
   ACKs ride on the next game message, so they include the player's turn time (`--delay 0.2`). Only two
   connections were reset in the whole capture, both by the deliberate Ctrl+C. No connection timed out, and TCP
   recovered every loss: the game ran to `GAME OVER` with both boards consistent.

6. **Where are the Ctrl+C disconnects in the capture?**
   `tcp.flags.reset == 1` shows two resets, one for each Ctrl+C on Client 1.

   *Second disconnect: a normal abrupt drop.* Frame 321 is `[RST, ACK]` from 192.168.10.2:59174, sent when Ctrl+C
   closed the socket with `SO_LINGER 0`. The server logged `ConnectionResetError` and held the seat. About 3.8 s
   later, Frames 330-332 are the new handshake from port 49196. Frame 333 is the `CONNECT` with the same name, and
   Frames 335-338 are the `STATE_RESUME` described in question 4.

   *First disconnect: the RST was lost.* There is no RST from the first connection (port 60622) when Ctrl+C was
   pressed. That segment was dropped by the impaired link, so the server still believed the old connection was
   alive (a half-open TCP connection). Using the unfiltered view:
   * Frames 119-122: Client 1 opens a new connection from port 59174 and sends `CONNECT` with the same name.
   * Frame 124: the server matches the name to the seat, sees its old socket still open, and closes it
     (`[FIN, ACK]` to port 60622). This is the half-open replacement path in `_apply_resume_locked`.
   * Frames 125-126: `STATE_RESUME` to both players (1037 and 1034 bytes).
   * Frame 129: Client 1's kernel no longer has a socket for port 60622, so it answers the FIN with a bare `[RST]`
     (`Win=0`, no ACK flag).

   ![Half-open replacement and resume](docs/sprint_5_screenshots/wireshark_half_open_resume.png)

   Reconnection worked even though the disconnect signal itself was lost. This is the case TCP keepalive and the
   "replace a stale socket on same-name CONNECT" rule were designed for.

### What the application sees

| Network event | Effect on the game | Why |
|---------------|--------------------|-----|
| Latency + jitter | Each move takes ~1 RTT longer to appear | Request/response protocol, one round trip per shot |
| Lost segment | Extra pause of ≥ 1 RTO, no error | TCP retransmits and delivers in order |
| Out-of-order arrival | Nothing visible | Kernel reorders before `recv()` |
| Link down long enough to fail keepalive, or client crash / Ctrl+C | Seat held, opponent notified, resume on rejoin | Section A.3 |

Server sends are bounded by a 5 s socket timeout and run inside the state lock. Game frames (< 2 KB) fit in the
socket send buffer, so `sendall` returns immediately and a lossy link never blocks the other player.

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

7. **What happens on the server when a client drops abruptly mid-game?**
   This run was recorded for the video, with the impairment active. Sam (Player_2) fired first and hit Austin's
   destroyer at (1,1). On Austin's turn, Client 1 was stopped with Ctrl+C. The server caught
   `ConnectionResetError: [Errno 104] Connection reset by peer` in that client's handler thread and did not crash.
   It marked Austin `TEMPORARILY_DISCONNECTED` and logged the preserved state (turn = Player_1, hits 0/1, 5 ships
   each). Austin re-ran the client and was matched to the held seat after **5.3 s** on a new socket (port 43202 →
   50482). The server sent `STATE_RESUME` to both players with identical state. Play continued, and Austin's later
   `quit` produced an immediate `FORFEIT`, which exercises the deliberate-leave path as well.

   ```text
   07:13:49 [INFO] Battle starts: Player_2 fires first (state=PLAYER_TURN)
   07:14:15 [INFO] Player_2 fires (0,0): MISS
   07:14:20 [INFO] Player_1 fires (0,0): MISS
   07:14:31 [INFO] Player_2 fires (1,1): HIT
   07:14:47 [WARNING] Player_1 'Austin'@192.168.10.2:43202 caught ConnectionResetError: [Errno 104] Connection reset by peer
   07:14:47 [INFO] Player_1 'Austin'@192.168.10.2:43202 disconnected in state PLAYER_TURN (ConnectionResetError: [Errno 104] Connection reset by peer)
   07:14:47 [WARNING] Player_1 'Austin'@192.168.10.2:43202 -> TEMPORARILY_DISCONNECTED (ConnectionResetError: [Errno 104] Connection reset by peer)
   07:14:47 [INFO] State preserved in memory for 60s: phase=PLAYER_TURN turn=Player_1 fleets_placed=['Player_1', 'Player_2'] hits={'Player_1': 0, 'Player_2': 1} ships_remaining={'Player_1': 5, 'Player_2': 5} wins={'Player_1': 0, 'Player_2': 0}
   07:14:52 [INFO] Connection from 192.168.10.2:50482
   07:14:52 [INFO] RECONNECT: 'Austin' matched held seat Player_1 after 5.3 s; new socket 192.168.10.2:50482 attached
   07:14:52 [INFO] Sending STATE_RESUME to both players: phase=PLAYER_TURN turn=Player_1 hits={'Player_1': 0, 'Player_2': 1} ships_remaining={'Player_1': 5, 'Player_2': 5}
   07:15:34 [INFO] Player_1 fires (1,1): MISS
   07:15:39 [INFO] Player_2 fires (1,0): SUNK (DESTROYER)
   07:15:46 [INFO] Player_1 'Austin'@192.168.10.2:50482 sent DISCONNECT
   07:15:46 [INFO] Player_1 'Austin'@192.168.10.2:50482 disconnected in state PLAYER_TURN (DISCONNECT message)
   07:15:46 [INFO] GAME_OVER: Player_2 wins (FORFEIT)
   07:15:46 [INFO] Round reset (state=WAITING_FOR_PLAYERS); session wins: {'Sam': 1}
   ```

   The rejoin came back within 5.3 s, before the first 10 s countdown line, so no `Holding … s left` line appears in
   this run. The countdown is shown in the localhost run in A.3.2.

8. **What does each player see?**
   Client 1 printed the abrupt-drop message and the exact rejoin command. Re-running that command resolved
   `server.reynolds.edu` through R1's DNS again. `STATE_RESUME` then restored both of Client 1's boards: the miss
   and the hit on its own fleet at (0,0) and (1,1), and its own miss on Sam's waters at (0,0). It was still
   Client 1's turn.

   ```text
   Sam fired at (1,1): HIT!
     Hits: you 0 | Sam 1   Ships afloat: you 5 | Sam 5   Session wins: you 0 | Sam 0
             YOUR FLEET                 Sam's WATERS
       0 1 2 3 4 5 6 7 8 9        0 1 2 3 4 5 6 7 8 9
     0 o # # # ~ ~ ~ ~ ~ ~      0 o ~ ~ ~ ~ ~ ~ ~ ~ ~
     1 # X ~ ~ # ~ # ~ ~ ~      1 ~ ~ ~ ~ ~ ~ ~ ~ ~ ~
     2 ~ ~ ~ ~ # ~ # ~ ~ ~      2 ~ ~ ~ ~ ~ ~ ~ ~ ~ ~
     ...
   *** YOUR TURN ***
   Fire at (row col, 0-9): ^C
   [Ctrl+C] Dropping the connection abruptly (TCP RST).
   Your seat is held by the server for its grace period (60 s by default). Rejoin with:
       python3 client.py -i server.reynolds.edu -p 8080 -n Austin
   ar-Client1:~/cs457-networked-battleship$ python3 client.py -i server.reynolds.edu -p 8080 -n Austin
   Resolved server.reynolds.edu -> 192.168.20.100

   === STATE_RESUME: rejoined as Player_1 vs Sam (phase PLAYER_TURN) ===
   Restored: 1 shots fired, 2 shots received, turn = Player_1
     Hits: you 0 | Sam 1   Ships afloat: you 5 | Sam 5   Session wins: you 0 | Sam 0
             YOUR FLEET                 Sam's WATERS
       0 1 2 3 4 5 6 7 8 9        0 1 2 3 4 5 6 7 8 9
     0 o # # # ~ ~ ~ ~ ~ ~      0 o ~ ~ ~ ~ ~ ~ ~ ~ ~
     1 # X ~ ~ # ~ # ~ ~ ~      1 ~ ~ ~ ~ ~ ~ ~ ~ ~ ~
     2 ~ ~ ~ ~ # ~ # ~ ~ ~      2 ~ ~ ~ ~ ~ ~ ~ ~ ~ ~
     ...
   *** YOUR TURN ***
   Fire at (row col, 0-9): 1 1

   You fired at (1,1): MISS!
   ```

   Client 2 (Sam) was told the opponent was temporarily disconnected, then that they had reconnected, with the same
   score line. Sam won after Austin typed `quit`:

   ```text
   ... Waiting for Austin (Player_1) to fire ...

   [SERVER] Austin (Player_1) lost their connection: TEMPORARILY_DISCONNECTED.
   [SERVER] Game state is held for 60 s while they reconnect...

   [SERVER] Austin reconnected. Resuming the match.
     Hits: you 1 | Austin 0   Ships afloat: you 5 | Austin 5   Session wins: you 0 | Austin 0
   ...
   Austin fired at (1,1): MISS!
   ...
   You fired at (1,0): SUNK!
     You sunk their DESTROYER!
   ...
   === GAME OVER ===
   Your opponent disconnected, so the round ends by forfeit.
   YOU WIN!
   Final hits : you 2 | Austin 0
   Session wins: you 1 | Austin 0
   ```

9. **Was any state lost?**
   No. Every value Client 1 had before the drop came back in `STATE_RESUME`:

   | | Before Ctrl+C | After `STATE_RESUME` |
   |---|---|---|
   | Score line | `Hits: you 0 \| Sam 1   Ships afloat: you 5 \| Sam 5   Session wins: you 0 \| Sam 0` | identical |
   | Own fleet | miss at (0,0), hit at (1,1) | identical |
   | Sam's waters | miss at (0,0) | identical |
   | Turn | Player_1 (`*** YOUR TURN ***`) | Player_1 (`*** YOUR TURN ***`) |

   The next `MOVE` (1,1) was accepted on the new connection. Sam's view matched (`Hits: you 1 | Austin 0`)
   before and after. Sam's following shot at (1,0) completed the sinking of the destroyer that had been hit before
   the drop, so the server kept the partial ship damage too.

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

- [x] Video walkthrough (≤ 10 min, own voice, 1080p H.264/AAC): [`sprint_5_video_walkthrough.mp4`](sprint_5_video_walkthrough.mp4), 7:20
- [x] Video: ~5 min network (topology, packet flow, R1 roles, DHCP/DNS, Wireshark) + ~5 min gameplay (concurrency, disconnect/reconnect)
- [x] Server preserves board, scores and turn order on an abrupt disconnect: §A.3, tests §A.3.3
- [x] Reconnecting client re-attaches and resumes without state loss: §A.3.2, tests §A.3.3
- [x] `sprint_5_degraded_network.pcap` + annotated screenshots of retransmissions, dup ACKs, RTT delays: §A.2
- [x] Combined report with Part A and Part B: this file
- [x] Deliverable #6 package: `README.md`, `client.py`, `server.py`, `sprint_0_sow.md`, `sprint_1_protocol.md`, `sprint_1_fsm.md`, `sprint_2_concurrency.md`, `sprint_4_topology.yaml`
- [x] Pushed to the public repository: https://github.com/AustinTaylorReynolds/cs457-networked-battleship
- [ ] Repository URL submitted on Canvas
