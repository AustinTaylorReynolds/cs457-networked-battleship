# Game State Machine (v3, Sprint 5 revision)

Sprint 5 adds stateful reconnection. A mid-round socket drop no longer goes straight to `GAME_OVER`. The round stays
in its current state, and the dropped seat's *player status* changes to `TEMPORARILY_DISCONNECTED`. Only an explicit
`DISCONNECT` or an expired grace timer ends the round early.

## Game FSM (server)

```mermaid
stateDiagram-v2
    [*] --> INIT
    INIT --> WAITING_FOR_PLAYERS : Server started and listening
    WAITING_FOR_PLAYERS --> WAITING_FOR_PLAYERS : 1st CONNECT (send JOINED, LOBBY_WAIT)
    WAITING_FOR_PLAYERS --> PLACING_SHIPS : 2nd CONNECT (send JOINED, GAME_START)
    WAITING_FOR_PLAYERS --> CLEANUP : Lone client disconnects

    PLACING_SHIPS --> PLACING_SHIPS : Invalid placement (ERROR) / one fleet ready (PLACEMENT_OK)
    PLACING_SHIPS --> PLACING_SHIPS : Socket drop (hold seat, PLAYER_DISCONNECTED) / same-name CONNECT (STATE_RESUME)
    PLACING_SHIPS --> PLAYER_TURN : Both fleets valid (send BATTLE_START)
    PLACING_SHIPS --> GAME_OVER : DISCONNECT msg (FORFEIT) or grace expired (RECONNECT_TIMEOUT)

    PLAYER_TURN --> EVALUATE_MOVE : Active player sends valid MOVE
    PLAYER_TURN --> PLAYER_TURN : Invalid or out-of-turn MOVE (send ERROR)
    PLAYER_TURN --> PLAYER_TURN : Socket drop (hold seat, PLAYER_DISCONNECTED) / same-name CONNECT (STATE_RESUME)
    PLAYER_TURN --> GAME_OVER : DISCONNECT msg (FORFEIT) or grace expired (RECONNECT_TIMEOUT)
    PLAYER_TURN --> CLEANUP : Grace expired while both players are away (no winner)

    EVALUATE_MOVE --> PLAYER_TURN : HIT, MISS, or SUNK with ships remaining (broadcast STATE_UPDATE)
    EVALUATE_MOVE --> GAME_OVER : Last ship sunk (broadcast STATE_UPDATE then GAME_OVER)

    GAME_OVER --> CLEANUP : Final results broadcast, record win
    CLEANUP --> WAITING_FOR_PLAYERS : Close sockets, cancel grace timers, reset round state, keep session wins
```

`EVALUATE_MOVE` only exists while `state_lock` is held, so no disconnect can be observed in it. A drop that races a
move is processed after the move completes.

## Player status (per seat, during `PLACING_SHIPS` / `PLAYER_TURN`)

```mermaid
stateDiagram-v2
    [*] --> CONNECTED : JOINED
    CONNECTED --> TEMPORARILY_DISCONNECTED : EOF / ConnectionResetError / BrokenPipeError / keepalive ETIMEDOUT
    TEMPORARILY_DISCONNECTED --> CONNECTED : CONNECT with same name within grace period (STATE_RESUME to both)
    CONNECTED --> CONNECTED : CONNECT with same name on a half-open socket (old socket closed, STATE_RESUME)
    TEMPORARILY_DISCONNECTED --> [*] : Grace period (default 60 s) expires -> GAME_OVER RECONNECT_TIMEOUT
    CONNECTED --> [*] : DISCONNECT message -> GAME_OVER FORFEIT
```
