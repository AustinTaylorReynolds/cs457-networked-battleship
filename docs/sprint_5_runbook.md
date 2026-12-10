# Sprint 5 Runbook: Link Impairment, Degraded Capture, Reconnect Demo, Video

This is the hands-on procedure for the Sprint 5 parts that need the CML lab. It builds on
[`sprint_4_runbook.md`](sprint_4_runbook.md): same lab, same node names (`ar-R1`, `ar-Client1`, `ar-Client2`, `ar-Server`).

Order matters: deploy the code first, then capture under impairment, then record the video.

| Step | Produces |
|------|----------|
| 1. Deploy the Sprint 5 code to the three Alpine nodes | n/a |
| 2. Baseline check with no impairment | ping RTT for comparison |
| 3. Apply link conditioning on R1 Gi0/3 ↔ ar-Server | Screenshot for report §A.1 |
| 4. Capture while playing under impairment | `sprint_5_degraded_network.pcap` |
| 5. Disconnect/reconnect run | Console logs for report §A.3 |
| 6. Analyse the PCAP in Wireshark | Annotated screenshots for report §A.2 |
| 7. Record the video | `sprint_5_video_walkthrough.mp4` |

---

## 1. Deploy the code on the CML nodes

The nodes pull from GitHub, so **commit and push the Sprint 5 code first**.

```bash
# ar-Server, ar-Client1, ar-Client2
cd ~/cs457-networked-battleship && git pull
# or, if the lab was wiped:
sudo apk update && sudo apk add git python3
git clone https://github.com/AustinTaylorReynolds/cs457-networked-battleship.git
cd cs457-networked-battleship
python3 server.py -h        # should list -g/--grace (confirms the new code)
```

If a client has no address after a lab restart, run `sudo udhcpc -i eth0` (see Sprint 4 troubleshooting).

## 2. Baseline (no impairment)

```bash
# ar-Client1
ping -4 -c 10 192.168.20.100
```
Expect ~4-8 ms RTT and 0% loss (matches the Sprint 4 report). Save the summary line for comparison.

## 3. Apply link conditioning (assignment §2.1)

1. In the CML canvas, click the link **ar-R1 Gi0/3 ↔ ar-Server eth0**. Impairing the server link affects both
   clients' traffic.
2. In the link's side panel open **Link Conditioning** (some CML versions call it *Edit Link Condition*). Enable it.
3. Set:
   * **Latency:** `100` ms
   * **Jitter:** `20` ms
   * **Loss:** `7` % (anything 5-10 is in spec; 7-10 gives more retransmissions to point at)
4. **Save / Apply**.
5. **Screenshot** the link-conditioning panel showing all three values. This goes in report §A.1.
6. Verify on ar-Client1:
   ```bash
   ping -4 -c 20 192.168.20.100
   ```
   Expect RTT well above 100 ms with visible spread (jitter) and some lost replies. Copy the summary lines into
   report §A.1. If the RTT comes out above 250 ms (some CML builds apply the delay in each direction), lower the
   latency to 60 ms so the measured RTT lands in 100-250 ms.

## 4. Capture under impairment → `sprint_5_degraded_network.pcap` (assignment §2.3)

1. Click the same link (**ar-R1 Gi0/3 ↔ ar-Server**) → **Packet Capture** → **Start**. Leave the filter blank.
2. Start the server and two clients. `--autoplay` plays a whole game by itself (about 100-170 moves), which produces
   plenty of lost segments to analyse:
   ```bash
   # ar-Server
   python3 server.py -p 8080
   # ar-Client1
   python3 client.py -i server.reynolds.edu -p 8080 -n Austin --autoplay --delay 0.2
   # ar-Client2
   python3 client.py -i server.reynolds.edu -p 8080 -n Sam --autoplay --delay 0.2
   ```
3. Optional but good for the report: during the game, press **Ctrl+C** on ar-Client1 and re-run the same command
   within 60 s. The capture then also shows the **RST**, the new **SYN** handshake and `STATE_RESUME`.
4. When `GAME OVER` prints, **Stop** the capture → **Download**. Rename it to exactly
   `sprint_5_degraded_network.pcap` and put it in the repository root.
5. Quick sanity check: in Wireshark, apply `tcp.analysis.retransmission`. If the count is very low, raise loss to
   10% and capture another game.

## 5. Disconnect / reconnect run (assignment §2.2, report §A.3)

Keep the impairment on (it shows that resume works over a lossy link). Use manual play so the boards are easy to read.

```bash
# ar-Server
python3 server.py -p 8080
# ar-Client1   (Player X)
python3 client.py -i server.reynolds.edu -p 8080 -n Austin
# ar-Client2   (Player O)
python3 client.py -i server.reynolds.edu -p 8080 -n Sam
```

1. Both clients type `auto` to place ships. Play 3-4 turns each so there are hits and misses on both boards.
2. On **ar-Client1**, wait until it is Client 1's turn and press **Ctrl+C**. Client 1 prints
   `[Ctrl+C] Dropping the connection abruptly (TCP RST)` and the rejoin command.
3. The server console shows:
   * `caught ConnectionResetError: [Errno 104] Connection reset by peer`
   * `-> TEMPORARILY_DISCONNECTED`
   * `State preserved in memory for 60s: phase=PLAYER_TURN turn=... hits=... ships_remaining=...`
   * `Holding Player_1's seat: 50 s left to reconnect` (every 10 s)
4. Client 2 shows `lost their connection: TEMPORARILY_DISCONNECTED` / `Game state is held for 60 s`.
5. Within 60 s, re-run on ar-Client1:
   ```bash
   python3 client.py -i server.reynolds.edu -p 8080 -n Austin
   ```
   * Server: `RECONNECT: 'Austin' matched held seat Player_1 after N s` and `Sending STATE_RESUME to both players`.
   * Client 1: `=== STATE_RESUME: rejoined as Player_1 vs Sam ===`, `Restored: N shots fired...`, both boards
     redrawn with the same hits/misses, the same scores, and `*** YOUR TURN ***`.
   * Client 2: `Sam reconnected. Resuming the match.`
6. Fire a shot from Client 1 to prove play continues.
7. **Copy all three consoles** (select the text in the CML console windows) into report §A.3.1.
8. Optional extra evidence: repeat but wait more than 60 s. The server logs `did not reconnect within 60 s` and
   Client 2 wins with `RECONNECT_TIMEOUT`.

Typing `quit` instead of Ctrl+C is a deliberate forfeit (sends `DISCONNECT`). Don't use it for this demo.

## 6. Analyse the PCAP (report §A.2)

Open `sprint_5_degraded_network.pcap` in Wireshark. Use `tcp.port == 8080` as a base filter.

| What | Display filter | Screenshot shows |
|------|----------------|------------------|
| Retransmissions | `tcp.port == 8080 && tcp.analysis.retransmission` | Packet list (black rows) and the expanded *[SEQ/ACK analysis]* of one retransmitted segment: "This frame is a (suspected) retransmission", "The RTO for this segment was: …" |
| Duplicate ACKs | `tcp.port == 8080 && tcp.analysis.duplicate_ack` | Dup ACK rows (`[TCP Dup ACK 123#1]`) and the frame they duplicate |
| Out-of-order / fast retransmit | `tcp.analysis.out_of_order \|\| tcp.analysis.fast_retransmission \|\| tcp.analysis.spurious_retransmission` | Any hits. Spurious retransmissions happen when the ACK, not the data, was lost |
| RTT / delay | `tcp.analysis.ack_rtt` and add `tcp.analysis.ack_rtt` as a column; also set *View → Time Display Format → Seconds Since Previous Displayed Packet* | ACK RTT values ≥ 100 ms, and gaps between a game message and its ACK |
| Overview | *Analyze → Expert Information* | Counts of each warning |
| Graph (optional) | *Statistics → TCP Stream Graphs → Round Trip Time* on a server→client stream | RTT scatter around 100-250 ms with spikes at retransmissions |

Annotate each screenshot (arrows/boxes in any image editor, or Wireshark *Packet Comments*). Save the images in
`docs/sprint_5_screenshots/`: `cml_link_condition.png`, `wireshark_retransmissions.png`, `wireshark_dup_acks.png`,
`wireshark_rtt.png`.

**Counting with tshark** (on any machine with Wireshark installed, for the numbers table in §A.2):
```bash
F=sprint_5_degraded_network.pcap
tshark -r $F -Y "tcp.port==8080" | wc -l
tshark -r $F -Y "tcp.port==8080 && tcp.analysis.retransmission" | wc -l
tshark -r $F -Y "tcp.port==8080 && tcp.analysis.duplicate_ack" | wc -l
tshark -r $F -Y "tcp.port==8080 && tcp.analysis.out_of_order" | wc -l
tshark -r $F -Y "tcp.port==8080 && tcp.analysis.ack_rtt" -T fields -e tcp.analysis.ack_rtt \
  | sort -n | awk '{a[NR]=$1} END {print "min",a[1],"median",a[int(NR/2)+1],"max",a[NR]}'
```

## 7. Video (`sprint_5_video_walkthrough.mp4`, max 10 min, your own voice)

Record with OBS (Settings → Output: Simple, MP4 or MKV + remux, x264), then normalise with:
```bash
ffmpeg -i raw.mkv -c:v libx264 -preset slow -crf 23 -pix_fmt yuv420p \
  -vf "scale=1920:1080:force_original_aspect_ratio=decrease,pad=1920:1080:(ow-iw)/2:(oh-ih)/2" \
  -r 30 -c:a aac -b:a 128k -movflags +faststart sprint_5_video_walkthrough.mp4
```
GitHub rejects files over 100 MB. If the MP4 is bigger, upload it (YouTube unlisted, Google Drive "anyone with
link", or OneDrive) and paste the link into the report and README. Git LFS also works.

### Suggested outline (talking points, not a script)

**Part 1: Network (0:00-5:00)**

| Time | Show | Say |
|------|------|-----|
| 0:00 | CML canvas | 1 router, 3 /24 subnets: A `192.168.10.0` (Client1, Gi0/1), B `192.168.11.0` (Client2, Gi0/2), C `192.168.20.0` (Server `.100`, Gi0/3). All connected routes, so no routing protocol. |
| 0:50 | `show ip route`, `show ip int brief` | Packet walk: Client1 `192.168.10.2` → default gateway Gi0/1 `.10.1` → R1 looks up `192.168.20.0/24` (connected) → out Gi0/3 → server `.20.100`. The return path is symmetric: server → its gateway Gi0/3 `.20.1` → R1 → Gi0/1 → Client1. |
| 1:50 | `show run` DHCP pools, `show ip dhcp binding`, `show hosts` | R1 roles: default gateway for all three subnets, DHCP for A and B (pools give IP, Option 3 gateway, Option 6 DNS), DNS server answering `server.reynolds.edu` → `192.168.20.100` from `ip host`. The server is static. |
| 2:40 | `sprint_4_dns_lookup.pcap` | UDP 53 query/response, matching transaction ID, A record. `client.py` does the same via `gethostbyname` before opening TCP 8080. |
| 3:10 | Game traffic in Wireshark (Follow TCP Stream) | Custom protocol: 4-byte big-endian length prefix + JSON. Show a `MOVE` and a `STATE_UPDATE`. |
| 3:40 | Link conditioning panel + `sprint_5_degraded_network.pcap` | 100 ms / 20 ms / 7% on Gi0/3. Retransmissions filter, Dup ACK filter, ACK RTT column. TCP hides the loss from the game: the app only sees delay. |

**Part 2: Gameplay (5:00-10:00)**

| Time | Show | Say |
|------|------|-----|
| 5:00 | Three consoles | Start `server.py -p 8080`, then both clients with `-i server.reynolds.edu`. Point out `Resolved server.reynolds.edu -> 192.168.20.100`. |
| 5:40 | Placement + a few turns | Thread per client + one lock. Turn enforcement: try firing out of turn or at a repeated cell → `NOT_YOUR_TURN` / `INVALID_MOVE`. Boards and score line update on both screens. |
| 7:00 | Ctrl+C on Client 1 | Server log: `ConnectionResetError`, `TEMPORARILY_DISCONNECTED`, state preserved, countdown. Client 2 notified. |
| 8:00 | Re-run Client 1 with same `-n` | `RECONNECT` + `STATE_RESUME` on both. Same boards, same scores, same turn. Fire a shot to prove play continues. |
| 9:00 | Wrap-up | Explicit `quit` = forfeit, silent drop = keepalive detection, grace timeout = `RECONNECT_TIMEOUT`. |
