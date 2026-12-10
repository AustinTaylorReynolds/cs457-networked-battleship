# CS 457 Networked Battleship

Two-player Battleship over TCP, written in Python with only the standard library. A threaded server owns all game
state. Each player runs a terminal client that resolves the server by DNS (`server.reynolds.edu`), places a fleet on
a 10x10 grid, and takes turns firing. The server enforces turns, scores every shot, keeps session wins, and
**survives abrupt disconnects**: a dropped player's seat is held for 60 s and they can rejoin mid-game with no state
lost.

Deployed and tested in Cisco CML on a single-router, three-subnet network (R1 = gateway + DHCP + DNS), including a
degraded link with 100 ms latency, 20 ms jitter and 5-10 % packet loss.

**Video walkthrough:** [`sprint_5_video_walkthrough.mp4`](sprint_5_video_walkthrough.mp4) (7:20, 1080p)

## Requirements

* Python 3.8+ (developed on 3.13, runs on the CML Alpine nodes' `python3`)
* No third-party packages
* For the network deployment: Cisco CML with the lab in `sprint_4_topology.yaml`

## Run

```bash
# terminal 1: server
python3 server.py -p 8080

# terminals 2 and 3: clients (localhost)
python3 client.py -i localhost -p 8080 -n Alice
python3 client.py -i localhost -p 8080 -n Bob

# in CML, clients use the DNS name served by R1
python3 client.py -i server.reynolds.edu -p 8080 -n Austin
```

### Command-line flags

| Program | Flag | Meaning |
|---------|------|---------|
| `server.py` | `-p, --port PORT` | **Required.** TCP port to listen on (binds `0.0.0.0`) |
| | `-g, --grace SECONDS` | How long a dropped player's seat is held for reconnection (default 60, range 1-3600) |
| | `-h` | Help |
| `client.py` | `-i, --hostname HOST` | **Required.** Server DNS name or IP, e.g. `server.reynolds.edu` |
| | `-p, --port PORT` | **Required.** Server port |
| | `-n, --name NAME` | Display name (prompted if omitted). **Reuse the same name to rejoin after a drop.** Names must be unique within a game |
| | `--autoplay` | Place ships and fire at random with no prompts (traffic generator for capture runs) |
| | `--delay SECONDS` | Pause between autoplay shots (default 0.5) |
| | `-h` | Help |

Exit codes: `0` normal, `1` DNS failure / cannot connect / lost connection, `2` bad arguments, `130` Ctrl+C.

## Playing

* Place ships as `row col H|V` (H grows right, V grows down), or type `auto` for a random fleet.
* Fire with `row col` (0-9). Both boards and the score line (hits, ships afloat, session wins) redraw after every shot.
* `quit` at any prompt leaves deliberately: **forfeit**.
* **Ctrl+C**, a closed terminal, a crash, or a network drop is treated as temporary. The opponent is told you are
  `TEMPORARILY_DISCONNECTED`, and the server keeps the boards, scores and turn. Re-run the client with the same `-n`
  within the grace period (the client prints the exact command) to receive `STATE_RESUME` and continue. If you don't
  return in time, the opponent wins with `RECONNECT_TIMEOUT`.

## Tests

```bash
python3 -m unittest discover -s tests -v
```
56 integration tests over real localhost sockets: framing (fragmented and coalesced frames, bad lengths, bad JSON),
lobby, placement, turn enforcement, concurrent moves, forfeits, reconnection and resume, grace expiry, CLI and DNS
error handling, and real `client.py` subprocesses.

## Repository layout

| Path | Contents |
|------|----------|
| `server.py` | Game server: accept loop, thread per client, single `state_lock`, FSM, reconnection grace timers |
| `client.py` | Terminal client: DNS resolution, board rendering, prompts, `STATE_RESUME` handling, autoplay |
| `tests/test_battleship.py` | Test suite |
| `sprint_0_sow.md` | Statement of Work (Sprint 0, revised in Sprints 2 and 5) |
| `sprint_1_protocol.md` | Application protocol: framing, all 14 message schemas, error codes, connection lifecycle |
| `sprint_1_fsm.md` | Server game FSM and per-player connection status diagrams |
| `sprint_2_concurrency.md` | Threading model, shared state, lock protocol, sequence diagrams (+ Sprint 5 reconnection addendum) |
| `sprint_4_topology.yaml` | Exported CML lab: R1, two DHCP client subnets, server subnet, external connector |
| `sprint_4_dns_lookup.pcap`, `sprint_4_network_report.md` | Sprint 4 DNS capture and network verification report |
| `sprint_5_degraded_network.pcap` | Sprint 5 capture of gameplay under link impairment |
| `sprint_5_report.md` | Sprint 5 report: impairment analysis, reconnection evidence, architecture and retrospective |
| `docs/sprint_4_runbook.md`, `docs/sprint_5_runbook.md` | Step-by-step CML procedures |
| `docs/sprint_5_checklist.md` | Short checklist for the Sprint 5 capture, evidence run and video |
| `docs/sprint_4_screenshots/`, `docs/sprint_5_screenshots/` | Report images |
| `docs/sample_gameplay_log.txt` | Example console log of two clients playing |
| `ai_prompts.md` | AI prompting and constraint strategy |

## Protocol in one paragraph

TCP, one JSON object per message, each preceded by a 4-byte big-endian length (`struct` `!I`). Clients send
`CONNECT`, `PLACE_SHIPS`, `MOVE` and `DISCONNECT`. The server sends `JOINED`, `LOBBY_WAIT`, `GAME_START`,
`PLACEMENT_OK`, `BATTLE_START`, `STATE_UPDATE` (to both players after every shot), `PLAYER_DISCONNECTED`,
`STATE_RESUME`, `GAME_OVER` and `ERROR`. Details are in [`sprint_1_protocol.md`](sprint_1_protocol.md).
