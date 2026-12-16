# Phase 24 · What did one timely answer cost?

**On the Phase 5 overload ramp, a 49,152-token cap cut compute cost per timely answer by 58.3%, from $0.01473 to $0.00615.** It delivered 52 of 108 on time versus 29 with unbounded admission. It cost less per timely answer in 3/3 repeats. All 56 refused offers under the cap remain in the denominator.

Per 1,000 timely output tokens the cost fell from $0.02253 to $0.00701. These synthetic streams measure valid delivery. They do not establish semantic correctness.

![Cost per timely answer and per thousand useful tokens for six Phase 5 policies](overload.png)

[Contract](../../plans/phase24-cost.md) · [Class and repeat details](costs.csv) · [Provenance](provenance.json) · [Replay](../../docs/phase24-cost.md)

## What is charged

Each policy pays for every dedicated worker from release through drain, including idle time between arrivals. Multiply summed seconds by worker count and the recorded Oregon Linux On-Demand rate of $0.9776/hour, then divide by pooled timely answers or their output tokens in thousands. A dash means no timely delivery. A class uses its group's entire clock. Do not sum class costs. The CSV keeps pooled tails separate from repeat tails.

The following bounds include preparation, idle time, retries and cleanup. Phase 1 also includes stopped time. Phase 15 shares its deployment with Phase 16 and appears once. These are conservative lifecycle bounds, separate from service costs. The December 14 [rate record](../2026-12-14-l4-validation/provenance.json) supplies $0.005 per address-hour and $0.08/GiB-month for 220 GiB gp3 over 720 hours. No archive retention or request ledger was recorded. S3 cost is unknown throughout.

| Phase and dated source | Worker-hours ≤ | EC2 $ ≤ | EBS $ ≤ | IPv4 $ ≤ | S3 |
|---|---:|---:|---:|---:|---|
| [1 · 2026-12-09](../2026-12-09-l4/report.md) | 0.9100 | 0.8896 | 0.0222 | 0.0046 | Unknown |
| [3 · 2026-12-09](../2026-12-09-l4-prefill/report.md) | 0.9139 | 0.8934 | 0.0223 | 0.0046 | Unknown |
| [5 · 2026-12-10](../2026-12-10-l4-overload/report.md) | 2.7764 | 2.7142 | 0.0679 | 0.0139 | Unknown |
| [14 · 2026-12-12](../2026-12-12-l4-disaggregation/provenance.json) | 3.5333 | 3.4542 | 0.0864 | 0.0177 | Unknown |
| [15 · 2026-12-12](../2026-12-12-l4-routing/provenance.json) | 3.1822 | 3.1109 | 0.0778 | 0.0159 | Unknown |
| [17B · 2026-12-13](../2026-12-13-l4-replication/provenance.json) | 7.0289 | 6.8714 | 0.1718 | 0.0351 | Unknown |
| [19 · 2026-12-13](../2026-12-13-l4-failover/provenance.json) | 3.4569 | 3.3795 | 0.0845 | 0.0173 | Unknown |
| [20 · 2026-12-13](../2026-12-13-l4-tier-budgets/provenance.json) | 3.2583 | 3.1853 | 0.0796 | 0.0163 | Unknown |
| [23 · 2026-12-14](../2026-12-14-l4-batching/provenance.json) | 4.4232 | 4.3241 | 0.1081 | 0.0221 | Unknown |

## Phase 1

Baseline generation. Short and long denote prompt families and c denotes concurrency. Open and burst each ran once. The retrospective interactive deadlines are 12/45 s.

| Workload | Policy | Timely / offered | Timely/s | EC2 $ | $/answer | $/1K useful tokens |
|---|---|---:|---:|---:|---:|---:|
| burst | direct | 32/32 | 6.058 | 0.0014345 | 0.0000448 | 0.0014009 |
| long-c1 | direct | 96/96 | 0.749 | 0.0348121 | 0.0003626 | 0.0113321 |
| long-c16 | direct | 96/96 | 2.900 | 0.0089902 | 0.0000936 | 0.0029265 |
| long-c4 | direct | 96/96 | 1.821 | 0.0143162 | 0.0001491 | 0.0046602 |
| long-c8 | direct | 96/96 | 2.444 | 0.0106646 | 0.0001111 | 0.0034716 |
| open | direct | 32/32 | 3.855 | 0.0022539 | 0.0000704 | 0.0022011 |
| short-c1 | direct | 96/96 | 0.925 | 0.0281771 | 0.0002935 | 0.0091722 |
| short-c16 | direct | 96/96 | 11.069 | 0.0023552 | 0.0000245 | 0.0007667 |
| short-c4 | direct | 96/96 | 3.388 | 0.0076950 | 0.0000802 | 0.0025049 |
| short-c8 | direct | 96/96 | 6.310 | 0.0041317 | 0.0000430 | 0.0013450 |

## Phase 3

Prefill contention. The c column in the workload is the incumbent count. Mixed runs include incumbents and arrivals. The retrospective interactive deadlines are 12/45 s.

| Workload | Policy | Timely / offered | Timely/s | EC2 $ | $/answer | $/1K useful tokens |
|---|---|---:|---:|---:|---:|---:|
| c0 solo | chunked-b1024-s8 | 12/12 | 0.463 | 0.0070395 | 0.0005866 | 0.0183322 |
| c0 solo | chunked-b16384-s8 | 12/12 | 0.486 | 0.0067037 | 0.0005586 | 0.0174576 |
| c0 solo | chunked-b2048-s16 | 12/12 | 0.498 | 0.0065452 | 0.0005454 | 0.0170448 |
| c0 solo | chunked-b2048-s32 | 12/12 | 0.503 | 0.0064726 | 0.0005394 | 0.0168557 |
| c0 solo | chunked-b2048-s4 | 12/12 | 0.502 | 0.0064897 | 0.0005408 | 0.0169002 |
| c0 solo | chunked-b2048-s8 | 12/12 | 0.507 | 0.0064323 | 0.0005360 | 0.0167508 |
| c0 solo | chunked-b4096-s8 | 12/12 | 0.491 | 0.0066382 | 0.0005532 | 0.0172871 |
| c0 solo | chunked-b512-s8 | 12/12 | 0.399 | 0.0081613 | 0.0006801 | 0.0212535 |
| c0 solo | chunked-b8192-s8 | 12/12 | 0.490 | 0.0066509 | 0.0005542 | 0.0173201 |
| c0 solo | unchunked-b16384-s8 | 12/12 | 0.502 | 0.0064977 | 0.0005415 | 0.0169210 |
| c1 mixed | chunked-b2048-s32 | 15/15 | 0.332 | 0.0122628 | 0.0008175 | 0.0106448 |
| c1 quiet | chunked-b2048-s32 | 3/3 | 0.116 | 0.0070248 | 0.0023416 | 0.0091468 |
| c16 mixed | chunked-b2048-s32 | 60/60 | 1.206 | 0.0135057 | 0.0002251 | 0.0010658 |
| c16 quiet | chunked-b2048-s32 | 48/48 | 1.619 | 0.0080504 | 0.0001677 | 0.0006551 |
| c32 mixed | chunked-b2048-s32 | 99/108 | 1.686 | 0.0159485 | 0.0001611 | 0.0006464 |
| c32 quiet | chunked-b2048-s32 | 96/96 | 2.795 | 0.0093274 | 0.0000972 | 0.0003795 |
| c4 mixed | chunked-b1024-s8 | 24/24 | 0.514 | 0.0126781 | 0.0005283 | 0.0036684 |
| c4 mixed | chunked-b16384-s8 | 24/24 | 0.496 | 0.0131448 | 0.0005477 | 0.0038035 |
| c4 mixed | chunked-b2048-s16 | 24/24 | 0.517 | 0.0125980 | 0.0005249 | 0.0036452 |
| c4 mixed | chunked-b2048-s32 | 24/24 | 0.515 | 0.0126455 | 0.0005269 | 0.0036590 |
| c4 mixed | chunked-b2048-s4 | 18/24 | 0.352 | 0.0138761 | 0.0007709 | 0.0042513 |
| c4 mixed | chunked-b2048-s8 | 24/24 | 0.521 | 0.0124975 | 0.0005207 | 0.0036162 |
| c4 mixed | chunked-b4096-s8 | 24/24 | 0.505 | 0.0129143 | 0.0005381 | 0.0037368 |
| c4 mixed | chunked-b512-s8 | 24/24 | 0.502 | 0.0129718 | 0.0005405 | 0.0037534 |
| c4 mixed | chunked-b8192-s8 | 24/24 | 0.499 | 0.0130511 | 0.0005438 | 0.0037764 |
| c4 mixed | unchunked-b16384-s8 | 24/24 | 0.505 | 0.0129069 | 0.0005378 | 0.0037346 |
| c4 quiet | chunked-b1024-s8 | 12/12 | 0.442 | 0.0073731 | 0.0006144 | 0.0024001 |
| c4 quiet | chunked-b16384-s8 | 12/12 | 0.441 | 0.0073811 | 0.0006151 | 0.0024027 |
| c4 quiet | chunked-b2048-s16 | 12/12 | 0.441 | 0.0073845 | 0.0006154 | 0.0024038 |
| c4 quiet | chunked-b2048-s32 | 12/12 | 0.441 | 0.0073958 | 0.0006163 | 0.0024075 |
| c4 quiet | chunked-b2048-s4 | 12/12 | 0.442 | 0.0073772 | 0.0006148 | 0.0024014 |
| c4 quiet | chunked-b2048-s8 | 12/12 | 0.442 | 0.0073666 | 0.0006139 | 0.0023980 |
| c4 quiet | chunked-b4096-s8 | 12/12 | 0.442 | 0.0073778 | 0.0006148 | 0.0024016 |
| c4 quiet | chunked-b512-s8 | 12/12 | 0.442 | 0.0073649 | 0.0006137 | 0.0023974 |
| c4 quiet | chunked-b8192-s8 | 12/12 | 0.442 | 0.0073724 | 0.0006144 | 0.0023999 |
| c4 quiet | unchunked-b16384-s8 | 12/12 | 0.443 | 0.0073482 | 0.0006123 | 0.0023920 |
| c8 mixed | chunked-b2048-s32 | 36/36 | 0.759 | 0.0128814 | 0.0003578 | 0.0019733 |
| c8 quiet | chunked-b2048-s32 | 24/24 | 0.858 | 0.0075998 | 0.0003167 | 0.0012369 |

## Phase 5

Overload. Every policy faced the same 108 offers. The 200 rejections and 22 cancellations across policies earn no useful output.

| Workload | Policy | Timely / offered | Timely/s | EC2 $ | $/answer | $/1K useful tokens |
|---|---|---:|---:|---:|---:|---:|
| ramp | bounded-queue | 36/108 | 0.028 | 0.3442087 | 0.0095614 | 0.0086289 |
| ramp | cache-aware | 50/108 | 0.042 | 0.3238495 | 0.0064770 | 0.0071141 |
| ramp | deadline-aware | 50/108 | 0.042 | 0.3229657 | 0.0064593 | 0.0069518 |
| ramp | priority-aware | 50/108 | 0.042 | 0.3214538 | 0.0064291 | 0.0075750 |
| ramp | token-budget | 52/108 | 0.044 | 0.3195431 | 0.0061451 | 0.0070097 |
| ramp | unbounded | 29/108 | 0.018 | 0.4271415 | 0.0147290 | 0.0225286 |

## Phase 14

Placement. Balanced is round robin and tuned is token-aware placement. Split uses BF16 and fp8 uses FP8. Price the four isolated shapes and mixed and seeded ramps with registered deadlines. The separate label and interference controls had no delivery objective.

| Workload | Policy | Timely / offered | Timely/s | EC2 $ | $/answer | $/1K useful tokens |
|---|---|---:|---:|---:|---:|---:|
| agent | balanced | 3/3 | 0.052 | 0.0310870 | 0.0103623 | 0.0202389 |
| agent | fp8 | 3/3 | 0.052 | 0.0313785 | 0.0104595 | 0.0204287 |
| agent | split | 3/3 | 0.049 | 0.0333797 | 0.0111266 | 0.0217316 |
| agent | tuned | 3/3 | 0.052 | 0.0315228 | 0.0105076 | 0.0205227 |
| chat | balanced | 3/3 | 0.115 | 0.0142134 | 0.0047378 | 0.0185071 |
| chat | fp8 | 3/3 | 0.114 | 0.0143259 | 0.0047753 | 0.0186536 |
| chat | split | 3/3 | 0.112 | 0.0145803 | 0.0048601 | 0.0189848 |
| chat | tuned | 3/3 | 0.114 | 0.0142602 | 0.0047534 | 0.0185680 |
| document | balanced | 3/3 | 0.107 | 0.0151621 | 0.0050540 | 0.0394845 |
| document | fp8 | 3/3 | 0.091 | 0.0179948 | 0.0059983 | 0.0468614 |
| document | split | 3/3 | 0.068 | 0.0240259 | 0.0080086 | 0.0625675 |
| document | tuned | 3/3 | 0.098 | 0.0166999 | 0.0055666 | 0.0434894 |
| long | balanced | 3/3 | 0.014 | 0.1163075 | 0.0387692 | 0.0189303 |
| long | fp8 | 3/3 | 0.014 | 0.1153541 | 0.0384514 | 0.0187751 |
| long | split | 3/3 | 0.014 | 0.1172022 | 0.0390674 | 0.0190759 |
| long | tuned | 3/3 | 0.014 | 0.1166545 | 0.0388848 | 0.0189867 |
| mixed | balanced | 48/48 | 0.172 | 0.1518538 | 0.0031636 | 0.0042984 |
| mixed | fp8 | 48/48 | 0.158 | 0.1651923 | 0.0034415 | 0.0046760 |
| mixed | split | 40/48 | 0.105 | 0.2072455 | 0.0051811 | 0.0066357 |
| mixed | tuned | 48/48 | 0.162 | 0.1611973 | 0.0033583 | 0.0045629 |
| seeded | balanced | 48/48 | 0.174 | 0.1495430 | 0.0031155 | 0.0042330 |
| seeded | fp8 | 48/48 | 0.162 | 0.1613147 | 0.0033607 | 0.0045662 |
| seeded | split | 44/48 | 0.130 | 0.1837426 | 0.0041760 | 0.0055211 |
| seeded | tuned | 48/48 | 0.172 | 0.1516771 | 0.0031599 | 0.0042934 |

## Phase 15

Routing. Price the hotspot and each intervention separately. The trigger consumes time outside the regular-offer denominator. Counterfactual probes do not represent a dispatched policy.

| Workload | Policy | Timely / offered | Timely/s | EC2 $ | $/answer | $/1K useful tokens |
|---|---|---:|---:|---:|---:|---:|
| probe hotspot clean | fewest | 274/288 | 8.803 | 0.0169049 | 0.0000617 | 0.0616967 |
| probe hotspot clean | home | 288/288 | 9.253 | 0.0169050 | 0.0000587 | 0.0586980 |
| probe hotspot clean | remaining | 288/288 | 9.252 | 0.0169064 | 0.0000587 | 0.0587028 |
| probe hotspot clean | round_robin | 255/288 | 8.192 | 0.0169067 | 0.0000663 | 0.0663007 |
| spare cycle clean | fewest | 435/768 | 7.996 | 0.0295479 | 0.0000679 | 0.0679262 |
| spare cycle clean | guard | 768/768 | 14.116 | 0.0295483 | 0.0000385 | 0.0384743 |
| spare cycle clean | home | 768/768 | 14.116 | 0.0295495 | 0.0000385 | 0.0384759 |
| spare cycle clean | remaining | 768/768 | 14.116 | 0.0295492 | 0.0000385 | 0.0384756 |
| spare cycle cold | fewest | 415/768 | 7.628 | 0.0295474 | 0.0000712 | 0.0711986 |
| spare cycle cold | guard | 765/768 | 14.051 | 0.0295696 | 0.0000387 | 0.0386530 |
| spare cycle cold | home | 762/768 | 14.006 | 0.0295480 | 0.0000388 | 0.0387769 |
| spare cycle cold | remaining | 762/768 | 13.994 | 0.0295728 | 0.0000388 | 0.0388094 |
| spare cycle delay | fewest | 464/768 | 8.529 | 0.0295474 | 0.0000637 | 0.0636797 |
| spare cycle delay | guard | 765/768 | 14.062 | 0.0295471 | 0.0000386 | 0.0386237 |
| spare cycle delay | home | 762/768 | 14.005 | 0.0295502 | 0.0000388 | 0.0387797 |
| spare cycle delay | remaining | 762/768 | 14.006 | 0.0295490 | 0.0000388 | 0.0387782 |
| spare shuffle clean | fewest | 325/768 | 5.973 | 0.0295496 | 0.0000909 | 0.0909219 |
| spare shuffle clean | guard | 768/768 | 14.117 | 0.0295475 | 0.0000385 | 0.0384733 |
| spare shuffle clean | home | 768/768 | 14.117 | 0.0295465 | 0.0000385 | 0.0384720 |
| spare shuffle clean | remaining | 768/768 | 14.117 | 0.0295471 | 0.0000385 | 0.0384728 |
| spare shuffle cold | fewest | 314/768 | 5.771 | 0.0295489 | 0.0000941 | 0.0941048 |
| spare shuffle cold | guard | 765/768 | 14.061 | 0.0295477 | 0.0000386 | 0.0386244 |
| spare shuffle cold | home | 762/768 | 14.005 | 0.0295494 | 0.0000388 | 0.0387787 |
| spare shuffle cold | remaining | 762/768 | 14.005 | 0.0295494 | 0.0000388 | 0.0387787 |
| spare shuffle delay | fewest | 319/768 | 5.864 | 0.0295467 | 0.0000926 | 0.0926229 |
| spare shuffle delay | guard | 765/768 | 14.061 | 0.0295480 | 0.0000386 | 0.0386248 |
| spare shuffle delay | home | 762/768 | 14.006 | 0.0295491 | 0.0000388 | 0.0387784 |
| spare shuffle delay | remaining | 762/768 | 14.006 | 0.0295475 | 0.0000388 | 0.0387763 |
| tight cycle clean | fewest | 605/768 | 11.120 | 0.0295480 | 0.0000488 | 0.0488396 |
| tight cycle clean | guard | 768/768 | 14.116 | 0.0295484 | 0.0000385 | 0.0384745 |
| tight cycle clean | home | 768/768 | 14.116 | 0.0295483 | 0.0000385 | 0.0384744 |
| tight cycle clean | remaining | 768/768 | 14.116 | 0.0295486 | 0.0000385 | 0.0384748 |
| tight cycle cold | fewest | 179/768 | 3.283 | 0.0296101 | 0.0001654 | 0.1654198 |
| tight cycle cold | guard | 762/768 | 14.006 | 0.0295484 | 0.0000388 | 0.0387775 |
| tight cycle cold | home | 599/768 | 11.010 | 0.0295467 | 0.0000493 | 0.0493268 |
| tight cycle cold | remaining | 229/768 | 4.206 | 0.0295711 | 0.0001291 | 0.1291313 |
| tight cycle delay | fewest | 471/768 | 8.657 | 0.0295480 | 0.0000627 | 0.0627347 |
| tight cycle delay | guard | 765/768 | 14.061 | 0.0295481 | 0.0000386 | 0.0386250 |
| tight cycle delay | home | 762/768 | 14.006 | 0.0295487 | 0.0000388 | 0.0387778 |
| tight cycle delay | remaining | 762/768 | 14.006 | 0.0295490 | 0.0000388 | 0.0387782 |
| tight shuffle clean | fewest | 281/768 | 5.165 | 0.0295492 | 0.0001052 | 0.1051572 |
| tight shuffle clean | guard | 768/768 | 14.116 | 0.0295479 | 0.0000385 | 0.0384738 |
| tight shuffle clean | home | 768/768 | 14.116 | 0.0295484 | 0.0000385 | 0.0384745 |
| tight shuffle clean | remaining | 768/768 | 14.116 | 0.0295480 | 0.0000385 | 0.0384740 |
| tight shuffle cold | fewest | 259/768 | 4.761 | 0.0295479 | 0.0001141 | 0.1140847 |
| tight shuffle cold | guard | 740/768 | 13.602 | 0.0295483 | 0.0000399 | 0.0399301 |
| tight shuffle cold | home | 741/768 | 13.620 | 0.0295488 | 0.0000399 | 0.0398770 |
| tight shuffle cold | remaining | 687/768 | 12.627 | 0.0295482 | 0.0000430 | 0.0430105 |
| tight shuffle delay | fewest | 288/768 | 5.293 | 0.0295491 | 0.0001026 | 0.1026009 |
| tight shuffle delay | guard | 765/768 | 14.061 | 0.0295491 | 0.0000386 | 0.0386263 |
| tight shuffle delay | home | 762/768 | 14.006 | 0.0295472 | 0.0000388 | 0.0387759 |
| tight shuffle delay | remaining | 762/768 | 14.007 | 0.0295470 | 0.0000388 | 0.0387756 |

## Phase 17B

Replication. Public denotes the Mooncake window, scored for stream validity. Other workloads require the label. Below, at and above refer to cache pressure. Cyclic and shuffled serial controls stay separate from batched ramps. Internal copies earn no answers or output tokens.

| Workload | Policy | Timely / offered | Timely/s | EC2 $ | $/answer | $/1K useful tokens |
|---|---|---:|---:|---:|---:|---:|
| above | cache_first | 70/108 | 0.369 | 0.1029233 | 0.0014703 | 0.0110981 |
| above | copy | 64/108 | 0.297 | 0.1168551 | 0.0018259 | 0.0131416 |
| above | fewest | 62/108 | 0.284 | 0.1187534 | 0.0019154 | 0.0137160 |
| above | home | 59/108 | 0.305 | 0.1049778 | 0.0017793 | 0.0122752 |
| above | least_work | 69/108 | 0.312 | 0.1202433 | 0.0017427 | 0.0128602 |
| above | predicted | 68/108 | 0.314 | 0.1175702 | 0.0017290 | 0.0125878 |
| above | round_robin | 72/108 | 0.257 | 0.1521542 | 0.0021133 | 0.0185283 |
| at | cache_first | 84/108 | 0.557 | 0.0819207 | 0.0009752 | 0.0079411 |
| at | copy | 76/108 | 0.429 | 0.0962166 | 0.0012660 | 0.0097583 |
| at | fewest | 81/108 | 0.530 | 0.0829789 | 0.0010244 | 0.0080672 |
| at | home | 77/108 | 0.520 | 0.0803888 | 0.0010440 | 0.0079123 |
| at | least_work | 78/108 | 0.439 | 0.0964111 | 0.0012360 | 0.0095608 |
| at | predicted | 78/108 | 0.439 | 0.0965018 | 0.0012372 | 0.0095698 |
| at | round_robin | 81/108 | 0.373 | 0.1179816 | 0.0014566 | 0.0130626 |
| below | cache_first | 95/108 | 0.788 | 0.0654792 | 0.0006893 | 0.0059375 |
| below | copy | 90/108 | 0.682 | 0.0717197 | 0.0007969 | 0.0066903 |
| below | fewest | 90/108 | 0.700 | 0.0698025 | 0.0007756 | 0.0065114 |
| below | home | 94/108 | 0.835 | 0.0611508 | 0.0006505 | 0.0054231 |
| below | least_work | 93/108 | 0.695 | 0.0726307 | 0.0007810 | 0.0066499 |
| below | predicted | 92/108 | 0.691 | 0.0722654 | 0.0007855 | 0.0066752 |
| below | round_robin | 92/108 | 0.553 | 0.0904179 | 0.0009828 | 0.0086260 |
| public | cache_first | 40/81 | 0.635 | 0.0342283 | 0.0008557 | 0.0609045 |
| public | copy | 38/81 | 0.597 | 0.0345699 | 0.0009097 | 0.0652262 |
| public | fewest | 47/81 | 0.631 | 0.0404699 | 0.0008611 | 0.0600444 |
| public | home | 47/81 | 0.747 | 0.0341627 | 0.0007269 | 0.0516833 |
| public | least_work | 39/81 | 0.620 | 0.0341873 | 0.0008766 | 0.0626141 |
| public | predicted | 39/81 | 0.617 | 0.0343120 | 0.0008798 | 0.0628425 |
| public | round_robin | 45/81 | 0.584 | 0.0418794 | 0.0009307 | 0.0652327 |
| spare cycle clean | fewest | 451/768 | 8.289 | 0.0295495 | 0.0000655 | 0.0655200 |
| spare cycle clean | guard | 768/768 | 14.115 | 0.0295506 | 0.0000385 | 0.0384773 |
| spare cycle clean | home | 768/768 | 14.115 | 0.0295512 | 0.0000385 | 0.0384781 |
| spare cycle clean | remaining | 768/768 | 14.115 | 0.0295498 | 0.0000385 | 0.0384763 |
| spare cycle cold | fewest | 421/768 | 7.738 | 0.0295504 | 0.0000702 | 0.0701910 |
| spare cycle cold | guard | 765/768 | 14.050 | 0.0295707 | 0.0000387 | 0.0386545 |
| spare cycle cold | home | 762/768 | 14.005 | 0.0295492 | 0.0000388 | 0.0387785 |
| spare cycle cold | remaining | 762/768 | 13.995 | 0.0295711 | 0.0000388 | 0.0388072 |
| spare cycle delay | fewest | 421/768 | 7.738 | 0.0295498 | 0.0000702 | 0.0701895 |
| spare cycle delay | guard | 765/768 | 14.061 | 0.0295479 | 0.0000386 | 0.0386247 |
| spare cycle delay | home | 762/768 | 14.005 | 0.0295497 | 0.0000388 | 0.0387792 |
| spare cycle delay | remaining | 762/768 | 14.005 | 0.0295502 | 0.0000388 | 0.0387797 |
| spare shuffle clean | fewest | 316/768 | 5.808 | 0.0295502 | 0.0000935 | 0.0935132 |
| spare shuffle clean | guard | 768/768 | 14.116 | 0.0295495 | 0.0000385 | 0.0384760 |
| spare shuffle clean | home | 768/768 | 14.116 | 0.0295492 | 0.0000385 | 0.0384755 |
| spare shuffle clean | remaining | 768/768 | 14.115 | 0.0295508 | 0.0000385 | 0.0384776 |
| spare shuffle cold | fewest | 326/768 | 5.992 | 0.0295495 | 0.0000906 | 0.0906427 |
| spare shuffle cold | guard | 765/768 | 14.060 | 0.0295501 | 0.0000386 | 0.0386276 |
| spare shuffle cold | home | 762/768 | 14.006 | 0.0295491 | 0.0000388 | 0.0387783 |
| spare shuffle cold | remaining | 762/768 | 14.005 | 0.0295501 | 0.0000388 | 0.0387797 |
| spare shuffle delay | fewest | 336/768 | 6.176 | 0.0295496 | 0.0000879 | 0.0879453 |
| spare shuffle delay | guard | 765/768 | 14.060 | 0.0295509 | 0.0000386 | 0.0386287 |
| spare shuffle delay | home | 762/768 | 14.005 | 0.0295501 | 0.0000388 | 0.0387797 |
| spare shuffle delay | remaining | 762/768 | 14.006 | 0.0295487 | 0.0000388 | 0.0387778 |
| tight cycle clean | fewest | 501/768 | 9.208 | 0.0295492 | 0.0000590 | 0.0589805 |
| tight cycle clean | guard | 768/768 | 14.115 | 0.0295498 | 0.0000385 | 0.0384763 |
| tight cycle clean | home | 768/768 | 14.115 | 0.0295499 | 0.0000385 | 0.0384765 |
| tight cycle clean | remaining | 768/768 | 14.116 | 0.0295491 | 0.0000385 | 0.0384755 |
| tight cycle cold | fewest | 169/768 | 3.106 | 0.0295505 | 0.0001749 | 0.1748551 |
| tight cycle cold | guard | 744/768 | 13.674 | 0.0295507 | 0.0000397 | 0.0397186 |
| tight cycle cold | home | 594/768 | 10.917 | 0.0295498 | 0.0000497 | 0.0497471 |
| tight cycle cold | remaining | 226/768 | 4.150 | 0.0295737 | 0.0001309 | 0.1308570 |
| tight cycle delay | fewest | 473/768 | 8.693 | 0.0295505 | 0.0000625 | 0.0624746 |
| tight cycle delay | guard | 765/768 | 14.060 | 0.0295501 | 0.0000386 | 0.0386276 |
| tight cycle delay | home | 762/768 | 14.005 | 0.0295502 | 0.0000388 | 0.0387798 |
| tight cycle delay | remaining | 762/768 | 14.005 | 0.0295496 | 0.0000388 | 0.0387789 |
| tight shuffle clean | fewest | 292/768 | 5.367 | 0.0295502 | 0.0001012 | 0.1011992 |
| tight shuffle clean | guard | 768/768 | 14.116 | 0.0295496 | 0.0000385 | 0.0384760 |
| tight shuffle clean | home | 768/768 | 14.116 | 0.0295489 | 0.0000385 | 0.0384751 |
| tight shuffle clean | remaining | 768/768 | 14.116 | 0.0295493 | 0.0000385 | 0.0384757 |
| tight shuffle cold | fewest | 305/768 | 5.606 | 0.0295499 | 0.0000969 | 0.0968848 |
| tight shuffle cold | guard | 748/768 | 13.748 | 0.0295496 | 0.0000395 | 0.0395049 |
| tight shuffle cold | home | 741/768 | 13.619 | 0.0295495 | 0.0000399 | 0.0398779 |
| tight shuffle cold | remaining | 698/768 | 12.819 | 0.0295717 | 0.0000424 | 0.0423663 |
| tight shuffle delay | fewest | 300/768 | 5.514 | 0.0295499 | 0.0000985 | 0.0984997 |
| tight shuffle delay | guard | 765/768 | 14.061 | 0.0295491 | 0.0000386 | 0.0386263 |
| tight shuffle delay | home | 762/768 | 14.005 | 0.0295494 | 0.0000388 | 0.0387787 |
| tight shuffle delay | remaining | 762/768 | 14.006 | 0.0295488 | 0.0000388 | 0.0387780 |

## Phase 19

Failover. Refusals pool saturation, 429 and 503 over all depths and warmth settings. Count the target, blockers, probes and other traffic once each. Include abandoned time, with no credit for abandoned output.

| Workload | Policy | Timely / offered | Timely/s | EC2 $ | $/answer | $/1K useful tokens |
|---|---|---:|---:|---:|---:|---:|
| healthy | cold | 564/576 | 4.071 | 0.0752392 | 0.0001334 | 0.0138104 |
| healthy | reject | 564/576 | 4.071 | 0.0752367 | 0.0001334 | 0.0138100 |
| healthy | wait | 564/576 | 4.072 | 0.0752276 | 0.0001334 | 0.0138083 |
| healthy | warm | 564/576 | 4.072 | 0.0752215 | 0.0001334 | 0.0138072 |
| refusals | cold | 1404/1728 | 2.911 | 0.2619680 | 0.0001866 | 0.0171221 |
| refusals | reject | 1656/1728 | 4.048 | 0.2221894 | 0.0001342 | 0.0139007 |
| refusals | wait | 1692/1728 | 4.069 | 0.2258430 | 0.0001335 | 0.0138181 |
| refusals | warm | 1728/1728 | 4.089 | 0.2295358 | 0.0001328 | 0.0137414 |
| slow | cold | 552/576 | 2.288 | 0.1310550 | 0.0002374 | 0.0245974 |
| slow | reject | 552/576 | 2.288 | 0.1310540 | 0.0002374 | 0.0245972 |
| slow | wait | 552/576 | 2.288 | 0.1310531 | 0.0002374 | 0.0245971 |
| slow | warm | 552/576 | 2.288 | 0.1310571 | 0.0002374 | 0.0245978 |
| terminated | cold | 51/51 | 3.149 | 0.0087951 | 0.0001725 | 0.0396177 |
| terminated | reject | 48/51 | 3.810 | 0.0068419 | 0.0001425 | 0.0356349 |
| terminated | wait | 48/51 | 3.811 | 0.0068411 | 0.0001425 | 0.0356309 |
| terminated | warm | 51/51 | 4.049 | 0.0068411 | 0.0001341 | 0.0308157 |

## Phase 20

Tier budgets. Equal means 2,048 on each worker. Split means 512 and 4,096. Count every class, including ongoing streams.

| Workload | Policy | Timely / offered | Timely/s | EC2 $ | $/answer | $/1K useful tokens |
|---|---|---:|---:|---:|---:|---:|
| balanced | adaptive equal | 48/48 | 0.723 | 0.0360461 | 0.0007510 | 0.0039971 |
| balanced | adaptive split | 48/48 | 0.724 | 0.0360308 | 0.0007506 | 0.0039954 |
| balanced | dedicated equal | 48/48 | 0.724 | 0.0360161 | 0.0007503 | 0.0039938 |
| balanced | dedicated split | 48/48 | 0.717 | 0.0363447 | 0.0007572 | 0.0040302 |
| balanced | priority equal | 48/48 | 0.652 | 0.0399785 | 0.0008329 | 0.0044332 |
| balanced | priority split | 48/48 | 0.643 | 0.0405329 | 0.0008444 | 0.0044947 |
| balanced | shared equal | 41/48 | 0.559 | 0.0398432 | 0.0009718 | 0.0044527 |
| balanced | shared split | 39/48 | 0.522 | 0.0406055 | 0.0010412 | 0.0045481 |
| batch | adaptive equal | 76/96 | 0.368 | 0.1120387 | 0.0014742 | 0.0080813 |
| batch | adaptive split | 74/96 | 0.358 | 0.1123071 | 0.0015177 | 0.0081123 |
| batch | dedicated equal | 69/96 | 0.301 | 0.1244594 | 0.0018038 | 0.0097753 |
| batch | dedicated split | 69/96 | 0.294 | 0.1272648 | 0.0018444 | 0.0099957 |
| batch | priority equal | 96/96 | 0.605 | 0.0862431 | 0.0008984 | 0.0053276 |
| batch | priority split | 92/96 | 0.573 | 0.0872275 | 0.0009481 | 0.0055193 |
| batch | shared equal | 84/96 | 0.532 | 0.0857829 | 0.0010212 | 0.0057280 |
| batch | shared split | 84/96 | 0.522 | 0.0873807 | 0.0010402 | 0.0058347 |
| reversal | adaptive equal | 78/102 | 0.490 | 0.0864234 | 0.0011080 | 0.0064505 |
| reversal | adaptive split | 75/102 | 0.422 | 0.0966355 | 0.0012885 | 0.0072289 |
| reversal | dedicated equal | 63/102 | 0.291 | 0.1177112 | 0.0018684 | 0.0106391 |
| reversal | dedicated split | 59/102 | 0.254 | 0.1260513 | 0.0021365 | 0.0116262 |
| reversal | priority equal | 75/102 | 0.416 | 0.0978486 | 0.0013046 | 0.0076313 |
| reversal | priority split | 72/102 | 0.396 | 0.0988324 | 0.0013727 | 0.0077261 |
| reversal | shared equal | 69/102 | 0.382 | 0.0980371 | 0.0014208 | 0.0076820 |
| reversal | shared split | 66/102 | 0.362 | 0.0989081 | 0.0014986 | 0.0077685 |

## Phase 23

Both workers remain reserved through every group. A measures residency with one idle peer. Public streams require valid completion. B measures routing, excluding one intervention per repeat from the offer count. C measures failover. The workload name gives mode, prefix tokens, busy fallback requests and injected refusal. In intact and kill, healthy means no pre-dispatch refusal. In-flight loss receives no credit for partial tokens.

| Workload | Policy | Timely / offered | Timely/s | EC2 $ | $/answer | $/1K useful tokens |
|---|---|---:|---:|---:|---:|---:|
| A-public | hold | 22/81 | 0.195 | 0.0614028 | 0.0027910 | 0.1744398 |
| A-public | native | 24/81 | 0.205 | 0.0634444 | 0.0026435 | 0.1652197 |
| A-public | off | 18/81 | 0.128 | 0.0762131 | 0.0042341 | 0.2646287 |
| A-public | refresh | 22/81 | 0.184 | 0.0649602 | 0.0029527 | 0.1845459 |
| A-synthetic | hold | 105/135 | 0.479 | 0.1191258 | 0.0011345 | 0.2836328 |
| A-synthetic | native | 102/135 | 0.455 | 0.1218600 | 0.0011947 | 0.2986766 |
| A-synthetic | off | 99/135 | 0.417 | 0.1287894 | 0.0013009 | 0.3252258 |
| A-synthetic | refresh | 99/135 | 0.435 | 0.1237218 | 0.0012497 | 0.3124287 |
| B-spare-cycle-clean | fewest | 459/768 | 8.437 | 0.0295479 | 0.0000644 | 0.0643746 |
| B-spare-cycle-clean | guard | 768/768 | 14.116 | 0.0295482 | 0.0000385 | 0.0384742 |
| B-spare-cycle-clean | home | 768/768 | 14.116 | 0.0295489 | 0.0000385 | 0.0384752 |
| B-spare-cycle-clean | remaining | 768/768 | 14.116 | 0.0295491 | 0.0000385 | 0.0384754 |
| B-spare-cycle-cold | fewest | 451/768 | 8.290 | 0.0295472 | 0.0000655 | 0.0655148 |
| B-spare-cycle-cold | guard | 765/768 | 14.051 | 0.0295692 | 0.0000387 | 0.0386526 |
| B-spare-cycle-cold | home | 762/768 | 14.006 | 0.0295483 | 0.0000388 | 0.0387773 |
| B-spare-cycle-cold | remaining | 762/768 | 13.996 | 0.0295693 | 0.0000388 | 0.0388049 |
| B-spare-cycle-delay | fewest | 413/768 | 7.591 | 0.0295470 | 0.0000715 | 0.0715423 |
| B-spare-cycle-delay | guard | 765/768 | 14.062 | 0.0295473 | 0.0000386 | 0.0386239 |
| B-spare-cycle-delay | home | 762/768 | 14.005 | 0.0295504 | 0.0000388 | 0.0387800 |
| B-spare-cycle-delay | remaining | 762/768 | 14.005 | 0.0295499 | 0.0000388 | 0.0387794 |
| B-spare-shuffle-clean | fewest | 348/768 | 6.396 | 0.0295485 | 0.0000849 | 0.0849093 |
| B-spare-shuffle-clean | guard | 768/768 | 14.116 | 0.0295484 | 0.0000385 | 0.0384745 |
| B-spare-shuffle-clean | home | 768/768 | 14.116 | 0.0295493 | 0.0000385 | 0.0384756 |
| B-spare-shuffle-clean | remaining | 768/768 | 14.116 | 0.0295497 | 0.0000385 | 0.0384762 |
| B-spare-shuffle-cold | fewest | 361/768 | 6.636 | 0.0295471 | 0.0000818 | 0.0818479 |
| B-spare-shuffle-cold | guard | 765/768 | 14.062 | 0.0295470 | 0.0000386 | 0.0386235 |
| B-spare-shuffle-cold | home | 764/768 | 14.042 | 0.0295489 | 0.0000387 | 0.0386766 |
| B-spare-shuffle-cold | remaining | 765/768 | 14.061 | 0.0295493 | 0.0000386 | 0.0386266 |
| B-spare-shuffle-delay | fewest | 387/768 | 7.114 | 0.0295471 | 0.0000763 | 0.0763491 |
| B-spare-shuffle-delay | guard | 765/768 | 14.061 | 0.0295474 | 0.0000386 | 0.0386240 |
| B-spare-shuffle-delay | home | 762/768 | 14.005 | 0.0295498 | 0.0000388 | 0.0387793 |
| B-spare-shuffle-delay | remaining | 763/768 | 14.023 | 0.0295500 | 0.0000387 | 0.0387287 |
| B-tight-cycle-clean | fewest | 394/768 | 7.242 | 0.0295488 | 0.0000750 | 0.0749968 |
| B-tight-cycle-clean | guard | 768/768 | 14.116 | 0.0295488 | 0.0000385 | 0.0384750 |
| B-tight-cycle-clean | home | 768/768 | 14.116 | 0.0295481 | 0.0000385 | 0.0384741 |
| B-tight-cycle-clean | remaining | 768/768 | 14.116 | 0.0295482 | 0.0000385 | 0.0384742 |
| B-tight-cycle-cold | fewest | 235/768 | 4.319 | 0.0295505 | 0.0001257 | 0.1257467 |
| B-tight-cycle-cold | guard | 762/768 | 14.005 | 0.0295505 | 0.0000388 | 0.0387801 |
| B-tight-cycle-cold | home | 585/768 | 10.753 | 0.0295467 | 0.0000505 | 0.0505073 |
| B-tight-cycle-cold | remaining | 584/768 | 10.735 | 0.0295473 | 0.0000506 | 0.0505947 |
| B-tight-cycle-delay | fewest | 533/768 | 9.796 | 0.0295498 | 0.0000554 | 0.0554405 |
| B-tight-cycle-delay | guard | 765/768 | 14.061 | 0.0295492 | 0.0000386 | 0.0386264 |
| B-tight-cycle-delay | home | 762/768 | 14.006 | 0.0295474 | 0.0000388 | 0.0387761 |
| B-tight-cycle-delay | remaining | 762/768 | 14.006 | 0.0295473 | 0.0000388 | 0.0387760 |
| B-tight-shuffle-clean | fewest | 323/768 | 5.937 | 0.0295498 | 0.0000915 | 0.0914854 |
| B-tight-shuffle-clean | guard | 768/768 | 14.115 | 0.0295499 | 0.0000385 | 0.0384764 |
| B-tight-shuffle-clean | home | 768/768 | 14.117 | 0.0295475 | 0.0000385 | 0.0384733 |
| B-tight-shuffle-clean | remaining | 768/768 | 14.116 | 0.0295481 | 0.0000385 | 0.0384741 |
| B-tight-shuffle-cold | fewest | 310/768 | 5.698 | 0.0295498 | 0.0000953 | 0.0953218 |
| B-tight-shuffle-cold | guard | 743/768 | 13.657 | 0.0295483 | 0.0000398 | 0.0397690 |
| B-tight-shuffle-cold | home | 747/768 | 13.731 | 0.0295476 | 0.0000396 | 0.0395551 |
| B-tight-shuffle-cold | remaining | 746/768 | 13.712 | 0.0295485 | 0.0000396 | 0.0396092 |
| B-tight-shuffle-delay | fewest | 292/768 | 5.367 | 0.0295484 | 0.0001012 | 0.1011933 |
| B-tight-shuffle-delay | guard | 765/768 | 14.060 | 0.0295495 | 0.0000386 | 0.0386268 |
| B-tight-shuffle-delay | home | 763/768 | 14.024 | 0.0295482 | 0.0000387 | 0.0387263 |
| B-tight-shuffle-delay | remaining | 762/768 | 14.006 | 0.0295478 | 0.0000388 | 0.0387767 |
| C-base-1024-0-429 | cold | 72/72 | 5.719 | 0.0068370 | 0.0000950 | 0.0098233 |
| C-base-1024-0-429 | reject | 69/72 | 5.480 | 0.0068382 | 0.0000991 | 0.0102675 |
| C-base-1024-0-429 | wait | 72/72 | 5.717 | 0.0068394 | 0.0000950 | 0.0098267 |
| C-base-1024-0-429 | warm | 72/72 | 5.718 | 0.0068389 | 0.0000950 | 0.0098260 |
| C-base-1024-0-503 | cold | 72/72 | 5.719 | 0.0068380 | 0.0000950 | 0.0098247 |
| C-base-1024-0-503 | reject | 69/72 | 5.480 | 0.0068388 | 0.0000991 | 0.0102684 |
| C-base-1024-0-503 | wait | 72/72 | 5.719 | 0.0068379 | 0.0000950 | 0.0098246 |
| C-base-1024-0-503 | warm | 72/72 | 5.719 | 0.0068374 | 0.0000950 | 0.0098239 |
| C-base-1024-0-healthy | cold | 72/72 | 5.719 | 0.0068381 | 0.0000950 | 0.0098248 |
| C-base-1024-0-healthy | reject | 72/72 | 5.719 | 0.0068375 | 0.0000950 | 0.0098239 |
| C-base-1024-0-healthy | wait | 72/72 | 5.718 | 0.0068388 | 0.0000950 | 0.0098258 |
| C-base-1024-0-healthy | warm | 72/72 | 5.718 | 0.0068384 | 0.0000950 | 0.0098253 |
| C-base-1024-0-saturation | cold | 72/72 | 5.719 | 0.0068379 | 0.0000950 | 0.0098246 |
| C-base-1024-0-saturation | reject | 69/72 | 5.480 | 0.0068381 | 0.0000991 | 0.0102674 |
| C-base-1024-0-saturation | wait | 72/72 | 5.719 | 0.0068380 | 0.0000950 | 0.0098248 |
| C-base-1024-0-saturation | warm | 72/72 | 5.718 | 0.0068391 | 0.0000950 | 0.0098263 |
| C-base-1024-4-429 | cold | 84/84 | 6.671 | 0.0068387 | 0.0000814 | 0.0064760 |
| C-base-1024-4-429 | reject | 81/84 | 6.433 | 0.0068381 | 0.0000844 | 0.0066648 |
| C-base-1024-4-429 | wait | 84/84 | 6.672 | 0.0068377 | 0.0000814 | 0.0064751 |
| C-base-1024-4-429 | warm | 84/84 | 6.672 | 0.0068374 | 0.0000814 | 0.0064748 |
| C-base-1024-4-503 | cold | 84/84 | 6.670 | 0.0068400 | 0.0000814 | 0.0064772 |
| C-base-1024-4-503 | reject | 81/84 | 6.433 | 0.0068382 | 0.0000844 | 0.0066649 |
| C-base-1024-4-503 | wait | 84/84 | 6.672 | 0.0068382 | 0.0000814 | 0.0064756 |
| C-base-1024-4-503 | warm | 84/84 | 6.671 | 0.0068385 | 0.0000814 | 0.0064758 |
| C-base-1024-4-healthy | cold | 84/84 | 6.671 | 0.0068387 | 0.0000814 | 0.0064760 |
| C-base-1024-4-healthy | reject | 84/84 | 6.670 | 0.0068401 | 0.0000814 | 0.0064774 |
| C-base-1024-4-healthy | wait | 84/84 | 6.670 | 0.0068401 | 0.0000814 | 0.0064774 |
| C-base-1024-4-healthy | warm | 84/84 | 6.672 | 0.0068382 | 0.0000814 | 0.0064756 |
| C-base-1024-4-saturation | cold | 84/84 | 6.672 | 0.0068380 | 0.0000814 | 0.0064754 |
| C-base-1024-4-saturation | reject | 81/84 | 6.431 | 0.0068403 | 0.0000844 | 0.0066670 |
| C-base-1024-4-saturation | wait | 84/84 | 6.671 | 0.0068383 | 0.0000814 | 0.0064757 |
| C-base-1024-4-saturation | warm | 84/84 | 6.671 | 0.0068388 | 0.0000814 | 0.0064761 |
| C-base-8192-0-429 | cold | 72/72 | 5.718 | 0.0068387 | 0.0000950 | 0.0098257 |
| C-base-8192-0-429 | reject | 69/72 | 5.481 | 0.0068367 | 0.0000991 | 0.0102653 |
| C-base-8192-0-429 | wait | 72/72 | 5.718 | 0.0068388 | 0.0000950 | 0.0098259 |
| C-base-8192-0-429 | warm | 72/72 | 5.719 | 0.0068379 | 0.0000950 | 0.0098246 |
| C-base-8192-0-503 | cold | 72/72 | 5.719 | 0.0068375 | 0.0000950 | 0.0098240 |
| C-base-8192-0-503 | reject | 69/72 | 5.479 | 0.0068391 | 0.0000991 | 0.0102690 |
| C-base-8192-0-503 | wait | 72/72 | 5.717 | 0.0068401 | 0.0000950 | 0.0098277 |
| C-base-8192-0-503 | warm | 72/72 | 5.718 | 0.0068387 | 0.0000950 | 0.0098258 |
| C-base-8192-0-healthy | cold | 72/72 | 5.718 | 0.0068382 | 0.0000950 | 0.0098250 |
| C-base-8192-0-healthy | reject | 72/72 | 5.717 | 0.0068401 | 0.0000950 | 0.0098278 |
| C-base-8192-0-healthy | wait | 72/72 | 5.718 | 0.0068386 | 0.0000950 | 0.0098256 |
| C-base-8192-0-healthy | warm | 72/72 | 5.718 | 0.0068382 | 0.0000950 | 0.0098251 |
| C-base-8192-0-saturation | cold | 72/72 | 5.718 | 0.0068390 | 0.0000950 | 0.0098261 |
| C-base-8192-0-saturation | reject | 69/72 | 5.480 | 0.0068387 | 0.0000991 | 0.0102683 |
| C-base-8192-0-saturation | wait | 72/72 | 5.719 | 0.0068378 | 0.0000950 | 0.0098245 |
| C-base-8192-0-saturation | warm | 72/72 | 5.718 | 0.0068383 | 0.0000950 | 0.0098252 |
| C-base-8192-4-429 | cold | 84/84 | 6.671 | 0.0068387 | 0.0000814 | 0.0064760 |
| C-base-8192-4-429 | reject | 81/84 | 6.434 | 0.0068376 | 0.0000844 | 0.0066643 |
| C-base-8192-4-429 | wait | 84/84 | 6.671 | 0.0068389 | 0.0000814 | 0.0064763 |
| C-base-8192-4-429 | warm | 84/84 | 6.671 | 0.0068391 | 0.0000814 | 0.0064764 |
| C-base-8192-4-503 | cold | 84/84 | 6.671 | 0.0068390 | 0.0000814 | 0.0064763 |
| C-base-8192-4-503 | reject | 81/84 | 6.431 | 0.0068402 | 0.0000844 | 0.0066669 |
| C-base-8192-4-503 | wait | 84/84 | 6.669 | 0.0068404 | 0.0000814 | 0.0064777 |
| C-base-8192-4-503 | warm | 84/84 | 6.670 | 0.0068393 | 0.0000814 | 0.0064766 |
| C-base-8192-4-healthy | cold | 84/84 | 6.671 | 0.0068384 | 0.0000814 | 0.0064758 |
| C-base-8192-4-healthy | reject | 84/84 | 6.669 | 0.0068408 | 0.0000814 | 0.0064780 |
| C-base-8192-4-healthy | wait | 84/84 | 6.671 | 0.0068389 | 0.0000814 | 0.0064762 |
| C-base-8192-4-healthy | warm | 84/84 | 6.673 | 0.0068370 | 0.0000814 | 0.0064744 |
| C-base-8192-4-saturation | cold | 84/84 | 6.671 | 0.0068391 | 0.0000814 | 0.0064765 |
| C-base-8192-4-saturation | reject | 81/84 | 6.433 | 0.0068381 | 0.0000844 | 0.0066648 |
| C-base-8192-4-saturation | wait | 84/84 | 6.672 | 0.0068379 | 0.0000814 | 0.0064753 |
| C-base-8192-4-saturation | warm | 84/84 | 6.671 | 0.0068387 | 0.0000814 | 0.0064761 |
| C-intact-8192-0-healthy | reject | 51/51 | 4.051 | 0.0068380 | 0.0001341 | 0.0308016 |
| C-kill-8192-0-healthy | reject | 48/51 | 3.812 | 0.0068391 | 0.0001425 | 0.0356202 |
| C-sustained-8192-4-429 | cold | 180/180 | 14.024 | 0.0069708 | 0.0000387 | 0.0048408 |
| C-sustained-8192-4-429 | reject | 177/180 | 13.837 | 0.0069474 | 0.0000393 | 0.0049273 |
| C-sustained-8192-4-429 | wait | 180/180 | 13.998 | 0.0069840 | 0.0000388 | 0.0048500 |
| C-sustained-8192-4-429 | warm | 180/180 | 13.989 | 0.0069885 | 0.0000388 | 0.0048531 |
| C-sustained-8192-4-503 | cold | 180/180 | 14.037 | 0.0069646 | 0.0000387 | 0.0048365 |
| C-sustained-8192-4-503 | reject | 177/180 | 13.770 | 0.0069814 | 0.0000394 | 0.0049513 |
| C-sustained-8192-4-503 | wait | 180/180 | 14.072 | 0.0069470 | 0.0000386 | 0.0048243 |
| C-sustained-8192-4-503 | warm | 180/180 | 14.011 | 0.0069775 | 0.0000388 | 0.0048455 |
