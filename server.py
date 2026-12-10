#!/usr/bin/env python3
"""Networked Battleship server (CS 457, Sprint 5).

Implements the design documents in the repository root:

* ``sprint_1_protocol.md``: TCP, UTF-8 JSON, 4-byte big-endian
  length-prefixed frames (struct format ``!I``).
* ``sprint_1_fsm.md``: INIT -> WAITING_FOR_PLAYERS -> PLACING_SHIPS ->
  PLAYER_TURN -> EVALUATE_MOVE -> GAME_OVER -> CLEANUP.
* ``sprint_2_concurrency.md``: the main thread runs ``accept()``; one daemon
  handler thread per client runs a blocking receive loop. One global lock
  (``state_lock``) protects all shared game state, and every handler follows
  acquire -> validate -> mutate -> broadcast -> release.

Sprint 5 adds stateful reconnection. If a player's socket drops mid-game
(EOF, ``ConnectionResetError``, ``BrokenPipeError``, keepalive timeout), the
seat is marked TEMPORARILY_DISCONNECTED and the round state is kept for a
grace period. A CONNECT with the same display name re-binds the new socket to
the seat and both players receive ``STATE_RESUME``. Only an explicit
``DISCONNECT`` (typing ``quit``) or an expired grace period forfeits.

Usage:
    python3 server.py -h
    python3 server.py -p 8080 [-g 60]
"""

import argparse
import json
import logging
import random
import socket
import struct
import sys
import threading
import time
from enum import Enum

log = logging.getLogger("battleship.server")

# ---------------------------------------------------------------------------
# Protocol constants
# ---------------------------------------------------------------------------
HEADER = struct.Struct("!I")        # 4-byte unsigned, network byte order
MAX_PAYLOAD = 64 * 1024             # sanity cap on a single JSON frame
SEND_TIMEOUT = 5.0                  # seconds; bounds every sendall()
CONNECT_TIMEOUT = 30.0              # seconds a new socket may stay silent
GRACE_PERIOD = 60.0                 # seconds a dropped player's seat is held
GRACE_LOG_EVERY = 10.0              # countdown log interval while held
KEEPALIVE = (10, 5, 6)              # idle s, probe interval s, probe count

BOARD_SIZE = 10
FLEET = {                           # ship name -> length (insertion ordered)
    "CARRIER": 5,
    "BATTLESHIP": 4,
    "CRUISER": 3,
    "SUBMARINE": 3,
    "DESTROYER": 2,
}
ROLES = ("Player_1", "Player_2")
CLIENT_MSG_TYPES = {"CONNECT", "PLACE_SHIPS", "MOVE", "DISCONNECT"}
MAX_NAME_LEN = 32


class State(Enum):
    """Server-side game FSM states (sprint_1_fsm.md)."""

    INIT = "INIT"
    WAITING_FOR_PLAYERS = "WAITING_FOR_PLAYERS"
    PLACING_SHIPS = "PLACING_SHIPS"
    PLAYER_TURN = "PLAYER_TURN"
    EVALUATE_MOVE = "EVALUATE_MOVE"
    GAME_OVER = "GAME_OVER"
    CLEANUP = "CLEANUP"


# States in which a round is in progress and a dropped seat is worth holding.
ACTIVE_STATES = (State.PLACING_SHIPS, State.PLAYER_TURN, State.EVALUATE_MOVE)


# ---------------------------------------------------------------------------
# Framing helpers
# ---------------------------------------------------------------------------
class FrameError(Exception):
    """The byte stream is corrupt (bad length); the stream cannot resync."""


class MalformedMessage(Exception):
    """A complete frame arrived but its payload is not valid JSON."""


class Rejected(Exception):
    """A request failed validation; carries the ERROR code to send back."""

    def __init__(self, code, text):
        super().__init__(text)
        self.code = code
        self.text = text


def recv_exact(sock, n, deadline=None):
    """Read exactly ``n`` bytes, accumulating chunks (TCP is a stream).

    Raises EOFError when the peer closes (``recv`` returns ``b""``).
    Socket timeouts are only used to bound sends, so a timeout here just
    means "still idle" and the loop keeps waiting, unless ``deadline`` (a
    ``time.monotonic()`` value) has passed. A timeout that carries an errno
    is different: it is the kernel's ETIMEDOUT after TCP keepalive or
    retransmission gave up, so the peer is unreachable and it is re-raised.
    """
    chunks = []
    remaining = n
    while remaining:
        try:
            chunk = sock.recv(remaining)
        except socket.timeout as exc:
            if exc.errno is not None:
                raise
            if deadline is not None and time.monotonic() > deadline:
                raise
            continue
        if not chunk:
            raise EOFError("peer closed the connection")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def recv_message(sock, deadline=None):
    """Read one length-prefixed JSON frame and return the decoded object."""
    (length,) = HEADER.unpack(recv_exact(sock, HEADER.size, deadline))
    if length == 0 or length > MAX_PAYLOAD:
        raise FrameError("illegal frame length %d" % length)
    payload = recv_exact(sock, length)
    try:
        return json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise MalformedMessage("payload is not valid UTF-8 JSON") from exc


def send_message(sock, msg):
    """Serialize ``msg`` and write header + payload as one frame."""
    data = json.dumps(msg).encode("utf-8")
    sock.sendall(HEADER.pack(len(data)) + data)


def enable_keepalive(sock, idle=KEEPALIVE[0], interval=KEEPALIVE[1],
                     count=KEEPALIVE[2]):
    """Turn on TCP keepalive so a silently vanished peer is detected.

    Without it, a client whose link goes down (no FIN, no RST) would leave
    its handler blocked in ``recv`` forever. With these values the kernel
    gives up after roughly ``idle + interval * count`` seconds of silence and
    ``recv`` raises ``TimeoutError`` (ETIMEDOUT). The per-option tuning is
    skipped where the platform lacks it.
    """
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
    except OSError:
        return
    for opt, value in (("TCP_KEEPIDLE", idle), ("TCP_KEEPINTVL", interval),
                       ("TCP_KEEPCNT", count)):
        if hasattr(socket, opt):
            try:
                sock.setsockopt(socket.IPPROTO_TCP, getattr(socket, opt),
                                value)
            except OSError:
                pass


def describe_exc(exc):
    """``ConnectionResetError: [Errno 104] ...`` style text for logs."""
    return "%s: %s" % (type(exc).__name__, exc)


def error_msg(code, text):
    """Build an ERROR message (protocol section 2.11)."""
    return {"msg_type": "ERROR", "error_code": code, "message": text}


def other_role(role):
    """Return the opposing role."""
    return ROLES[1] if role == ROLES[0] else ROLES[0]


def is_int(value):
    """True for real integers (``bool`` is excluded on purpose)."""
    return isinstance(value, int) and not isinstance(value, bool)


# ---------------------------------------------------------------------------
# Fleet validation (pure function, no shared state)
# ---------------------------------------------------------------------------
def build_board(ships):
    """Validate a PLACE_SHIPS fleet and return a 10x10 grid of ship names.

    Raises ``Rejected`` with MALFORMED_MESSAGE for structurally bad input or
    INVALID_PLACEMENT for rule violations (wrong set, out of bounds, overlap).
    """
    if not isinstance(ships, list):
        raise Rejected("MALFORMED_MESSAGE", "payload.ships must be a list.")
    grid = [[None] * BOARD_SIZE for _ in range(BOARD_SIZE)]
    seen = set()
    for ship in ships:
        if not isinstance(ship, dict):
            raise Rejected("MALFORMED_MESSAGE", "Each ship must be an object.")
        name = ship.get("name")
        row, col = ship.get("row"), ship.get("col")
        orient = ship.get("orientation")
        if not isinstance(name, str) or not is_int(row) or not is_int(col):
            raise Rejected("MALFORMED_MESSAGE",
                           "Ship needs name, integer row and integer col.")
        if orient not in ("H", "V"):
            raise Rejected("MALFORMED_MESSAGE", "orientation must be H or V.")
        if name not in FLEET or name in seen:
            raise Rejected("INVALID_PLACEMENT",
                           "Unknown or duplicate ship '%s'." % name)
        seen.add(name)
        for i in range(FLEET[name]):
            r = row + (i if orient == "V" else 0)
            c = col + (i if orient == "H" else 0)
            if not (0 <= r < BOARD_SIZE and 0 <= c < BOARD_SIZE):
                raise Rejected("INVALID_PLACEMENT",
                               "%s is out of bounds." % name)
            if grid[r][c] is not None:
                raise Rejected("INVALID_PLACEMENT",
                               "%s overlaps %s." % (name, grid[r][c]))
            grid[r][c] = name
    if seen != set(FLEET):
        raise Rejected("INVALID_PLACEMENT",
                       "Fleet must contain exactly: " + ", ".join(FLEET))
    return grid


# ---------------------------------------------------------------------------
# Server
# ---------------------------------------------------------------------------
class Connection:
    """One client socket. ``role`` and ``name`` are set on CONNECT."""

    def __init__(self, sock, addr):
        self.sock = sock
        self.addr = addr
        self.role = None
        self.name = None
        self.closed = False
        self.quit = False             # True once the client sent DISCONNECT

    def label(self):
        """Short text for log lines."""
        who = "%s '%s'" % (self.role, self.name) if self.role else "new"
        return "%s@%s:%s" % (who, self.addr[0], self.addr[1])


class GameServer:
    """All shared game state lives here, guarded by ``state_lock``.

    Helpers whose names end in ``_locked`` assume the caller already holds
    ``state_lock`` and never acquire it themselves (it is not reentrant).
    """

    def __init__(self, host="0.0.0.0", port=0, grace_period=GRACE_PERIOD,
                 grace_log_every=GRACE_LOG_EVERY):
        self.host = host
        self.port = port
        self.grace_period = grace_period
        self.grace_log_every = grace_log_every
        self.server_sock = None
        self._stop = threading.Event()
        self.state_lock = threading.Lock()
        self.fsm_state = State.INIT
        self.session_wins = {}            # display name -> rounds won
        self._reset_round_locked()

    # -- lifecycle ---------------------------------------------------------
    def start(self):
        """Bind and listen (INIT -> WAITING_FOR_PLAYERS)."""
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((self.host, self.port))
        sock.listen(5)
        sock.settimeout(1.0)              # lets the accept loop notice stop
        self.server_sock = sock
        self.port = sock.getsockname()[1]
        with self.state_lock:
            self.fsm_state = State.WAITING_FOR_PLAYERS
        log.info("Listening on %s:%d (state=WAITING_FOR_PLAYERS)",
                 self.host, self.port)

    def serve_forever(self):
        """Accept loop; never reads game traffic, so it never blocks on it."""
        while not self._stop.is_set():
            try:
                sock, addr = self.server_sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break                     # listening socket was closed
            sock.settimeout(SEND_TIMEOUT)
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            enable_keepalive(sock)
            conn = Connection(sock, addr)
            log.info("Connection from %s:%s", addr[0], addr[1])
            threading.Thread(target=self.client_loop, args=(conn,),
                             daemon=True).start()

    def shutdown(self):
        """Stop accepting and close every client socket."""
        self._stop.set()
        if self.server_sock:
            try:                      # wakes a blocked accept() immediately
                self.server_sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass                  # not supported on every OS; poll covers
            self.server_sock.close()
        with self.state_lock:
            for conn in list(self.clients.values()):
                self._close_conn(conn)

    # -- per-client thread -------------------------------------------------
    def client_loop(self, conn):
        """Blocking receive loop for one client (runs in its own thread)."""
        deadline = time.monotonic() + CONNECT_TIMEOUT
        reason = "handler exited"
        try:
            while True:
                # Blocking reads happen OUTSIDE the lock.
                try:
                    msg = recv_message(
                        conn.sock, deadline if conn.role is None else None)
                except MalformedMessage as exc:
                    with self.state_lock:
                        self._send_locked(
                            conn, error_msg("MALFORMED_MESSAGE", str(exc)))
                    continue
                if self.handle_message(conn, msg):
                    reason = "DISCONNECT message" if conn.quit else "closed"
                    break
        except EOFError:
            reason = "EOF: peer closed the connection (TCP FIN)"
            if not conn.closed:       # not a close the server itself did
                log.info("%s closed the connection (EOF)", conn.label())
        except FrameError as exc:
            reason = "corrupt frame"
            log.warning("%s sent a corrupt frame: %s", conn.label(), exc)
            with self.state_lock:
                self._send_locked(
                    conn, error_msg("MALFORMED_MESSAGE", str(exc)))
        except socket.timeout as exc:
            reason = describe_exc(exc)
            if exc.errno is None:     # our own CONNECT deadline
                log.info("%s never sent CONNECT; dropping", conn.label())
            elif not conn.closed:     # kernel ETIMEDOUT: peer unreachable
                log.warning("%s caught %s", conn.label(), reason)
        except OSError as exc:            # ConnectionReset, BrokenPipe, ...
            reason = describe_exc(exc)
            if not conn.closed:
                log.warning("%s caught %s", conn.label(), reason)
        except Exception as exc:          # never let one client kill us
            reason = describe_exc(exc)
            log.exception("Unexpected error in handler for %s", conn.label())
        finally:
            self.handle_disconnect(conn, reason)

    def handle_message(self, conn, msg):
        """Process one message. Returns True when the connection should end.

        Lock protocol: acquire, validate, mutate, broadcast, release.
        """
        with self.state_lock:                               # 1. ACQUIRE
            if conn.closed:
                return True
            try:
                mtype = msg.get("msg_type") if isinstance(msg, dict) else None
                if mtype not in CLIENT_MSG_TYPES:
                    raise Rejected("MALFORMED_MESSAGE",
                                   "Unknown or missing msg_type.")
                if mtype == "DISCONNECT":
                    log.info("%s sent DISCONNECT", conn.label())
                    conn.quit = True
                    return True
                parsed = self._validate_locked(conn, mtype, msg)  # 2. VALIDATE
            except Rejected as rej:
                log.info("Rejected %s from %s: %s",
                         rej.code, conn.label(), rej.text)
                self._send_locked(conn, error_msg(rej.code, rej.text))
                return rej.code == "SERVER_FULL"
            self._apply_locked(conn, mtype, parsed)   # 3. MUTATE 4. BROADCAST
            return False                                    # 5. RELEASE

    def handle_disconnect(self, conn, reason="closed"):
        """Decide what a lost connection means for the game.

        * Never joined, already replaced, or closed by the server: just close.
        * Mid-game drop (EOF, RST, BrokenPipe, keepalive timeout): hold the
          seat for the grace period (stateful reconnection, Sprint 5).
        * Mid-game DISCONNECT message: the player quit, so forfeit.
        * Lobby: nothing to preserve, so CLEANUP.
        """
        with self.state_lock:
            role = conn.role
            if conn.closed or role is None or \
                    self.clients.get(role) is not conn:
                self._close_conn(conn)    # stale, rejected, or never joined
                return
            log.info("%s disconnected in state %s (%s)",
                     conn.label(), self.fsm_state.name, reason)
            if self.fsm_state in ACTIVE_STATES:
                if not conn.quit:
                    self._hold_seat_locked(conn, reason)
                    return
                self._close_conn(conn)
                self._finish_round_locked(other_role(role), "FORFEIT")
            else:                         # lobby: no GAME_OVER, just CLEANUP
                self._cleanup_locked()

    # -- stateful reconnection (Sprint 5) ---------------------------------
    def _hold_seat_locked(self, conn, reason):
        """Mark ``conn``'s player TEMPORARILY_DISCONNECTED and keep state."""
        role = conn.role
        self._close_conn(conn)
        deadline = time.monotonic() + self.grace_period
        self.away[role] = deadline
        log.warning("%s -> TEMPORARILY_DISCONNECTED (%s)", conn.label(),
                    reason)
        log.info("State preserved in memory for %ds: phase=%s turn=%s "
                 "fleets_placed=%s hits=%s ships_remaining=%s wins=%s",
                 self.grace_period, self.fsm_state.name, self.active_turn,
                 sorted(self.ready), self.round_hits,
                 self._ships_remaining_locked(), self._wins_locked())
        self._broadcast_locked({
            "msg_type": "PLAYER_DISCONNECTED", "player": role,
            "player_name": conn.name, "status": "TEMPORARILY_DISCONNECTED",
            "grace_seconds": int(self.grace_period),
            "message": "%s disconnected. Waiting %d s for them to reconnect."
                       % (conn.name, self.grace_period)})
        threading.Thread(target=self._grace_watch, args=(role, deadline),
                         daemon=True).start()

    def _grace_watch(self, role, deadline):
        """Count down one held seat; forfeit it if nobody reconnects.

        ``deadline`` doubles as a token: if the player reconnects (or drops
        again, or the round ends) ``self.away[role]`` no longer equals it and
        this watcher exits without touching anything.
        """
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                break
            if self._stop.wait(min(self.grace_log_every, left)):
                return                    # server shutting down
            with self.state_lock:
                if self.away.get(role) != deadline:
                    return
                left = deadline - time.monotonic()
                if left >= 1:
                    log.info("Holding %s's seat: %d s left to reconnect",
                             role, round(left))
        with self.state_lock:
            if self.away.get(role) != deadline:
                return
            del self.away[role]
            log.warning("%s did not reconnect within %d s", role,
                        self.grace_period)
            if other_role(role) in self.away:
                log.info("Both players are gone; abandoning the round")
                self._cleanup_locked()
            else:
                self._finish_round_locked(other_role(role),
                                          "RECONNECT_TIMEOUT")

    def _apply_resume_locked(self, conn, role):
        """Re-bind a returning player's new socket to their seat."""
        old = self.clients[role]
        if not old.closed:
            # The client noticed the drop before we did (half-open TCP).
            log.warning("%s rejoined while its old connection %s looked "
                        "alive; replacing it", old.name, old.label())
            self._close_conn(old)
        held = self.away.pop(role, None)
        conn.role, conn.name = role, old.name
        self.clients[role] = conn
        if held is not None:
            log.info("RECONNECT: '%s' matched held seat %s after %.1f s; "
                     "new socket %s:%s attached", conn.name, role,
                     self.grace_period - (held - time.monotonic()),
                     conn.addr[0], conn.addr[1])
        else:
            log.info("RECONNECT: '%s' re-attached to %s from %s:%s",
                     conn.name, role, conn.addr[0], conn.addr[1])
        log.info("Sending STATE_RESUME to both players: phase=%s turn=%s "
                 "hits=%s ships_remaining=%s", self.fsm_state.name,
                 self.active_turn, self.round_hits,
                 self._ships_remaining_locked())
        for r in ROLES:
            self._send_locked(self.clients[r],
                              self._resume_msg_locked(r, role))

    def _resume_msg_locked(self, role, reconnected):
        """Everything ``role`` needs to redraw their screen from scratch.

        Each player only learns their own ship positions; for the opponent's
        board they get just the cells they fired at and whether each hit.
        """
        opp = other_role(role)

        def shots_by(shooter):
            target = self.boards.get(other_role(shooter))
            return [[r, c, "HIT" if target and target[r][c] else "MISS"]
                    for r, c in sorted(self.shots[shooter])]

        return {
            "msg_type": "STATE_RESUME", "assigned_role": role,
            "reconnected_player": reconnected,
            "phase": self.fsm_state.name,
            "opponent_name": self.clients[opp].name,
            "opponent_connected": opp not in self.away,
            "my_ships": self.fleets.get(role),
            "opponent_ready": opp in self.ready,
            "my_shots": shots_by(role),
            "opponent_shots": shots_by(opp),
            "active_turn": self.active_turn,
            "hits": dict(self.round_hits),
            "ships_remaining": self._ships_remaining_locked(),
            "wins": self._wins_locked(),
            "message": "%s reconnected. Resuming the match."
                       % self.clients[reconnected].name}

    # -- validation (no mutation) -----------------------------------------
    def _validate_locked(self, conn, mtype, msg):
        """Raise ``Rejected`` on any problem; return parsed data otherwise."""
        if mtype == "CONNECT":
            return self._validate_connect_locked(conn, msg)
        if conn.role is None:
            raise Rejected("WRONG_PHASE", "Send CONNECT first.")
        if mtype == "PLACE_SHIPS":
            return self._validate_place_locked(conn, msg)
        return self._validate_move_locked(conn, msg)

    def _check_identity(self, conn, msg):
        if msg.get("player_id") != conn.role:
            raise Rejected("MALFORMED_MESSAGE",
                           "player_id does not match your assigned role.")

    def _validate_connect_locked(self, conn, msg):
        """Return ``("RESUME", role)`` for a returning player during an
        active round, or ``("JOIN", name)`` for a new lobby player."""
        if conn.role is not None:
            raise Rejected("WRONG_PHASE", "You have already joined.")
        name = msg.get("player_id")
        name = name.strip() if isinstance(name, str) else None
        if self.fsm_state in ACTIVE_STATES and name:
            for role, seat in self.clients.items():
                if seat.name == name:
                    return "RESUME", role
        if (len(self.clients) >= len(ROLES)
                or self.fsm_state != State.WAITING_FOR_PLAYERS):
            raise Rejected("SERVER_FULL",
                           "The game room is full. A disconnected player "
                           "can rejoin using their original name.")
        if not name or len(name) > MAX_NAME_LEN:
            raise Rejected("MALFORMED_MESSAGE",
                           "player_id must be a 1-%d character name."
                           % MAX_NAME_LEN)
        if any(seat.name == name for seat in self.clients.values()):
            # Names identify a seat on reconnect, so they must be unique.
            raise Rejected("NAME_TAKEN",
                           "'%s' is already in this game; pick another name."
                           % name)
        return "JOIN", name

    def _validate_place_locked(self, conn, msg):
        if self.fsm_state != State.PLACING_SHIPS:
            raise Rejected("WRONG_PHASE", "Not accepting fleets right now.")
        self._check_identity(conn, msg)
        if conn.role in self.ready:
            raise Rejected("INVALID_PLACEMENT", "Fleet already submitted.")
        payload = msg.get("payload")
        if not isinstance(payload, dict):
            raise Rejected("MALFORMED_MESSAGE", "Missing payload object.")
        grid = build_board(payload.get("ships"))
        # Keep a clean copy of the fleet so STATE_RESUME can return it.
        fleet = [{k: ship[k] for k in ("name", "row", "col", "orientation")}
                 for ship in payload["ships"]]
        return grid, fleet

    def _validate_move_locked(self, conn, msg):
        # Order matches sprint_2_concurrency.md section 3.3.
        if self.fsm_state != State.PLAYER_TURN:
            raise Rejected("WRONG_PHASE", "No battle is in progress.")
        self._check_identity(conn, msg)
        if conn.role != self.active_turn:
            raise Rejected("NOT_YOUR_TURN", "It is not your turn.")
        payload = msg.get("payload")
        if not isinstance(payload, dict) or not is_int(payload.get("row")) \
                or not is_int(payload.get("col")):
            raise Rejected("MALFORMED_MESSAGE",
                           "MOVE needs integer payload.row and payload.col.")
        row, col = payload["row"], payload["col"]
        if not (0 <= row < BOARD_SIZE and 0 <= col < BOARD_SIZE):
            raise Rejected("INVALID_MOVE", "Coordinates must be 0-9.")
        if (row, col) in self.shots[conn.role]:
            raise Rejected("INVALID_MOVE", "You already fired at that cell.")
        return row, col

    # -- mutation + broadcast ---------------------------------------------
    def _apply_locked(self, conn, mtype, parsed):
        if mtype == "CONNECT":
            self._apply_connect_locked(conn, parsed)
        elif mtype == "PLACE_SHIPS":
            self._apply_place_locked(conn, parsed)
        else:
            self._apply_move_locked(conn, parsed)

    def _apply_connect_locked(self, conn, parsed):
        kind, value = parsed
        if kind == "RESUME":
            self._apply_resume_locked(conn, value)
            return
        name = value
        role = next(r for r in ROLES if r not in self.clients)
        conn.role, conn.name = role, name
        self.clients[role] = conn
        log.info("%s joined as %s", name, role)
        self._send_locked(conn, {
            "msg_type": "JOINED", "assigned_role": role,
            "message": "Joined as %s." % role.replace("_", " ")})
        if len(self.clients) < len(ROLES):
            self._send_locked(conn, {
                "msg_type": "LOBBY_WAIT",
                "message": "Waiting for Player 2 to join..."})
            return
        self.fsm_state = State.PLACING_SHIPS
        log.info("Two players present: state=PLACING_SHIPS")
        for r in ROLES:
            self._send_locked(self.clients[r], {
                "msg_type": "GAME_START", "assigned_role": r,
                "opponent_name": self.clients[other_role(r)].name,
                "message": "Game starting. Place your ships."})

    def _apply_place_locked(self, conn, parsed):
        role = conn.role
        grid, fleet = parsed
        self.boards[role] = grid
        self.fleets[role] = fleet
        self.ships_left[role] = dict(FLEET)
        self.ready.add(role)
        log.info("%s fleet accepted", role)
        both_ready = len(self.ready) == len(ROLES)
        self._send_locked(conn, {
            "msg_type": "PLACEMENT_OK", "opponent_ready": both_ready,
            "message": ("Fleet accepted. Opponent is ready." if both_ready
                        else "Fleet accepted. Waiting for opponent.")})
        if both_ready:
            self.active_turn = random.choice(ROLES)
            self.fsm_state = State.PLAYER_TURN
            log.info("Battle starts: %s fires first (state=PLAYER_TURN)",
                     self.active_turn)
            self._broadcast_locked({
                "msg_type": "BATTLE_START", "active_turn": self.active_turn,
                "message": "All ships placed. %s fires first."
                           % self.active_turn.replace("_", " ")})

    def _apply_move_locked(self, conn, cell):
        shooter = conn.role
        defender = other_role(shooter)
        row, col = cell
        self.fsm_state = State.EVALUATE_MOVE
        self.shots[shooter].add(cell)
        ship = self.boards[defender][row][col]
        result, sunk = "MISS", None
        if ship is not None:
            self.round_hits[shooter] += 1
            self.ships_left[defender][ship] -= 1
            result = "HIT"
            if self.ships_left[defender][ship] == 0:
                result, sunk = "SUNK", ship
        remaining = self._ships_remaining_locked()
        won = remaining[defender] == 0
        log.info("%s fires (%d,%d): %s%s", shooter, row, col, result,
                 " (%s)" % sunk if sunk else "")
        # One STATE_UPDATE carries the shot AND the full score table, and goes
        # to both clients before the lock is released.
        self._broadcast_locked({
            "msg_type": "STATE_UPDATE", "shooter": shooter,
            "row": row, "col": col, "last_move_result": result,
            "sunk_ship": sunk,
            # null on the final shot: GAME_OVER follows immediately
            "active_turn": None if won else defender,
            "hits": dict(self.round_hits),
            "ships_remaining": remaining,
            "wins": self._wins_locked()})
        if won:
            self._finish_round_locked(shooter, "ALL_SHIPS_SUNK")
        else:
            self.active_turn = defender
            self.fsm_state = State.PLAYER_TURN

    def _finish_round_locked(self, winner, reason):
        """Record the win, broadcast GAME_OVER, then CLEANUP."""
        winner_conn = self.clients.get(winner)
        if winner_conn is not None:
            name = winner_conn.name
            self.session_wins[name] = self.session_wins.get(name, 0) + 1
        self.fsm_state = State.GAME_OVER
        log.info("GAME_OVER: %s wins (%s)", winner, reason)
        if winner_conn is not None:
            self._broadcast_locked({
                "msg_type": "GAME_OVER", "winner": winner, "reason": reason,
                "final_hits": dict(self.round_hits),
                "wins": self._wins_locked()})
        self._cleanup_locked()

    # -- shared helpers (lock must be held) -------------------------------
    def _reset_round_locked(self):
        """Clear all per-round state; ``session_wins`` is kept."""
        self.clients = {}                          # role -> Connection
        self.away = {}                             # role -> grace deadline
        self.boards = {}                           # role -> 10x10 grid
        self.fleets = {}                           # role -> placed ship list
        self.shots = {r: set() for r in ROLES}     # cells each player fired
        self.ships_left = {}                       # role -> {ship: cells}
        self.ready = set()
        self.active_turn = None
        self.round_hits = {r: 0 for r in ROLES}

    def _cleanup_locked(self):
        """CLEANUP: close sockets, reset round, return to the lobby."""
        self.fsm_state = State.CLEANUP
        for conn in list(self.clients.values()):
            self._close_conn(conn)
        self._reset_round_locked()
        self.fsm_state = State.WAITING_FOR_PLAYERS
        log.info("Round reset (state=WAITING_FOR_PLAYERS); session wins: %s",
                 self.session_wins)

    def _ships_remaining_locked(self):
        # A player who has not placed yet still has the whole fleet.
        return {r: sum(1 for left in self.ships_left.get(r, FLEET).values()
                       if left > 0)
                for r in ROLES}

    def _wins_locked(self):
        return {r: self.session_wins.get(self.clients[r].name, 0)
                if r in self.clients else 0 for r in ROLES}

    def _broadcast_locked(self, msg):
        """Send the same message to both players, in a fixed order."""
        for role in ROLES:
            if role in self.clients:
                self._send_locked(self.clients[role], msg)

    def _send_locked(self, conn, msg):
        """Send one frame; a dead peer never hangs or crashes the server.

        On failure the socket is shut down, which wakes that client's handler
        thread with EOF, and that thread runs the normal disconnect path in
        ``handle_disconnect`` (no recursion inside the lock). Sends to a
        player who is TEMPORARILY_DISCONNECTED are skipped; STATE_RESUME
        brings them up to date when they return.
        """
        if conn.closed:
            return False
        try:
            send_message(conn.sock, msg)
            return True
        except OSError as exc:        # Reset, BrokenPipe, send timeout
            log.warning("Send to %s failed: %s", conn.label(),
                        describe_exc(exc))
            try:
                conn.sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            return False

    def _close_conn(self, conn):
        """Shutdown (wakes a blocked recv in its thread) then close."""
        if conn.closed:
            return
        conn.closed = True
        try:
            conn.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            conn.sock.close()
        except OSError:
            pass


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def port_number(text):
    """argparse type: a TCP port in 1-65535."""
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError("port must be an integer") from None
    if not 1 <= value <= 65535:
        raise argparse.ArgumentTypeError("port must be between 1 and 65535")
    return value


def grace_seconds(text):
    """argparse type: a reconnect grace period in seconds (1-3600)."""
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError("grace must be a number") from None
    if not 1 <= value <= 3600:
        raise argparse.ArgumentTypeError("grace must be 1-3600 seconds")
    return value


def parse_args(argv=None):
    """Parse ``-h`` (built in), ``-p`` and the optional ``-g``."""
    parser = argparse.ArgumentParser(
        prog="server.py",
        description="Networked Battleship game server (2 players, TCP).")
    parser.add_argument("-p", "--port", type=port_number, required=True,
                        help="listening port (binds to 0.0.0.0)")
    parser.add_argument("-g", "--grace", type=grace_seconds,
                        default=GRACE_PERIOD,
                        help="seconds a dropped player's seat is held for "
                             "reconnection (default %(default)g)")
    return parser.parse_args(argv)


def main(argv=None):
    """Entry point; returns the process exit code."""
    args = parse_args(argv)
    logging.basicConfig(level=logging.INFO, stream=sys.stdout,
                        format="%(asctime)s [%(levelname)s] %(message)s",
                        datefmt="%H:%M:%S")
    server = GameServer("0.0.0.0", args.port, grace_period=args.grace)
    try:
        server.start()
    except OSError as exc:
        print("[ERROR] Cannot listen on port %d: %s" % (args.port, exc),
              file=sys.stderr)
        return 1
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down.")
    finally:
        server.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
