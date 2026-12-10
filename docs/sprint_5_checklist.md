# Sprint 5 Checklist: Final Stretch

Capture and Wireshark analysis are done. What's left: two counts, screenshots, the video, then commit.

**Which tab is which (bottom console bar in CML):**

| Tab | What it is | Prompt / commands |
|-----|------------|-------------------|
| **AR-R1** | The router (Cisco IOS) | `R1>` · only place `show …` works |
| **AR-SERVER** | Game server (Linux) | `ar-Server:~$` · `cd ~/cs457-networked-battleship` |
| **AR-CLIENT1** | Player 1 (Linux) | `ar-Client1:~$` · same folder |
| **AR-CLIENT2** | Player 2 (Linux) | `ar-Client2:~$` · same folder |
| **AR-R1-GIG…** (magnifier) | Packet capture on Gi0/3. Not a console, ignore it | n/a |

---

## 1. Two Wireshark counts (laptop, 2 min)
- [ ] Filter `tcp.port==8080`, write down **Displayed: ___**
- [ ] Filter `tcp.port==8080 && tcp.analysis.out_of_order`, write down **Displayed: ___**

## 2. Annotate screenshots (laptop, ~20 min)
Save to `docs/sprint_5_screenshots/` with these exact names. Red boxes plus short labels.

- [ ] `cml_link_condition.png`: box 100 / 20 / 7 / Enable
- [ ] `wireshark_retransmissions.png`: row 203, RTO 431 ms, "from frame 199"
- [ ] `wireshark_dup_acks.png`: row 139, "Duplicate to ACK in frame 135"
- [ ] `wireshark_reconnect_gap.png`: 321 RST · 330-333 rejoin · 335-338 STATE_RESUME loss · 339-340 Dup ACK
- [ ] `wireshark_half_open_resume.png`: 119-122 rejoin · 124 FIN to old socket · 125-126 STATE_RESUME · 129 RST
- [ ] `wireshark_rtt.png`: RTT column 0.09-0.12 s, iRTT 200 ms

## 3. Before you hit record
- [ ] OBS: 1920x1080, 30 fps, MP4, mic on. Do a 10 s test and play it back
- [ ] AR-R1 tab: press Enter, then run `terminal length 0`
- [ ] Server and clients **not** running yet; impairment still on
- [ ] Wireshark open with the pcap and your annotated screenshots ready

## 4. Video (≤ 10 min, your voice)

**Part 1: Network (~5 min)**

| Tab | Do | Say |
|-----|----|-----|
| CML canvas | Point at the nodes | 1 router, 3 subnets: Client1 `.10.0/24` on Gi0/1, Client2 `.11.0/24` on Gi0/2, Server `.20.100` on Gi0/3 |
| **AR-R1** | `show ip interface brief`, `show ip route` | Gateways on each interface; connected routes; path Client1 → Gi0/1 → R1 → Gi0/3 → Server, and back |
| **AR-R1** | `show ip dhcp binding`, `show hosts` | R1 hands out IPs to both clients and answers DNS for `server.reynolds.edu` |
| **AR-CLIENT1** | `ip addr show eth0`, `ip route`, `cat /etc/resolv.conf` | What the client got from R1: `.10.2`, gateway `.10.1`, DNS `.10.1` |
| Wireshark | Sprint 4 DNS pcap, then the degraded pcap and your annotated screenshots | DNS on UDP 53; length-prefix + JSON protocol; 100/20/7 % impairment → retransmissions, dup ACKs, ~200 ms RTT; frame 124 half-open recovery |

**Part 2: Gameplay (~5 min)**

| Tab | Do | Say |
|-----|----|-----|
| **AR-SERVER** | `python3 server.py -p 8080` | One thread per client, one lock |
| **AR-CLIENT1** | `python3 client.py -i server.reynolds.edu -p 8080 -n Austin` | DNS resolves to `192.168.20.100` |
| **AR-CLIENT2** | `python3 client.py -i server.reynolds.edu -p 8080 -n Sam` | Second player joins |
| Both clients | `auto` to place, then play until each side has **a hit or two** | Turns alternate; board and score update on both |
| **AR-CLIENT1** | On its turn: **Ctrl+C** | Abrupt drop, not a quit |
| **AR-SERVER** | Show the log | `ConnectionResetError` → `TEMPORARILY_DISCONNECTED`, state preserved, countdown |
| **AR-CLIENT2** | Show the notice | Opponent temporarily disconnected, game held 60 s |
| **AR-CLIENT1** | **↑ + Enter** to rejoin | `STATE_RESUME`: same boards, same score, same turn; fire a shot |
| Wrap-up | n/a | `quit` = forfeit; no return in 60 s = timeout win |

## 5. After recording
- [ ] **Before closing anything**, copy text from AR-SERVER, AR-CLIENT1 (include the score line just before Ctrl+C) and AR-CLIENT2 into `docs/sprint_5_console_logs.txt`
- [ ] Check video is ≤ 10:00 with audible sound. Over 100 MB? Upload (YouTube unlisted / OneDrive) and keep the link
- [ ] Send Claude: the two counts, the console logs, the video link. Claude fills the last report blanks
- [ ] Commit, push, submit the repo URL on Canvas
