### Trials

| Arm | valid | invalid | failed | unknown |
|---|---:|---:|---:|---:|
| `positron` | 31 | 38 | 0 | 0 |
| `linux` | 33 | 23 | 0 | 0 |
| `linux-tuned` | 33 | 35 | 0 | 0 |

Complete blocks: 30.

### Per-arm distributions across boots

Median of the per-boot values, with [minimum, lower quartile, upper quartile, maximum] across boots.

| Metric | unit | `positron` | `linux` | `linux-tuned` |
|---|---|---|---|---|
| sequential/p50_ns | ms | 0.165 [0.157, 0.163, 0.169, 0.178] | 0.569 [0.513, 0.551, 0.588, 0.645] | 0.480 [0.422, 0.458, 0.585, 0.620] |
| sequential/p99_ns | ms | 0.224 [0.177, 0.210, 0.259, 0.426] | 0.905 [0.696, 0.826, 0.983, 1.559] | 1.093 [0.629, 0.901, 1.935, 3.811] |
| sequential/cpu_ns_per_request | ms | 0.561 [0.527, 0.545, 0.586, 0.660] | 1.174 [0.942, 1.138, 1.214, 1.313] | 3.096 [2.682, 2.863, 3.738, 4.230] |
| sequential/mean_ns | ms | 0.169 [0.158, 0.166, 0.176, 0.188] | 0.590 [0.528, 0.572, 0.620, 0.688] | 0.552 [0.465, 0.511, 0.626, 0.703] |
| sequential/p95_ns | ms | 0.183 [0.166, 0.176, 0.194, 0.223] | 0.726 [0.615, 0.704, 0.755, 0.923] | 0.715 [0.528, 0.604, 0.838, 1.009] |
| sequential/max_ns | ms | 0.508 [0.277, 0.406, 0.587, 4.760] | 1.478 [0.884, 1.173, 2.624, 4.184] | 6.951 [1.029, 4.843, 8.403, 16.642] |
| sequential/wire_bytes_per_request | bytes | 520.000 [520.000, 520.000, 520.000, 520.000] | 682.000 [682.000, 682.000, 682.000, 682.000] | 682.000 [682.000, 682.000, 682.000, 682.000] |
| sequential/wire_frames_per_request | frames | 7.000 [7.000, 7.000, 7.000, 7.000] | 10.000 [10.000, 10.000, 10.000, 10.000] | 10.000 [10.000, 10.000, 10.000, 10.000] |
| paced/p50_ns | ms | 0.297 [0.241, 0.279, 0.371, 0.485] | 1.097 [0.918, 1.013, 1.171, 1.434] | 0.805 [0.604, 0.723, 0.855, 1.028] |
| paced/p99_ns | ms | 0.748 [0.553, 0.685, 0.884, 6.353] | 2.019 [1.566, 1.834, 2.272, 4.357] | 5.072 [1.835, 3.782, 6.699, 10.564] |
| paced/cpu_ns_per_request | ms | 29.828 [29.181, 29.803, 29.850, 29.888] | 2.294 [1.912, 2.154, 2.505, 3.021] | 40.119 [39.932, 40.103, 40.138, 40.190] |
| paced/mean_ns | ms | 0.352 [0.279, 0.329, 0.398, 0.792] | 1.145 [0.940, 1.080, 1.243, 1.440] | 1.006 [0.813, 0.913, 1.115, 1.546] |
| paced/p95_ns | ms | 0.606 [0.442, 0.564, 0.685, 4.516] | 1.589 [1.170, 1.485, 1.800, 2.471] | 1.827 [1.008, 1.490, 2.388, 4.309] |
| paced/max_ns | ms | 1.301 [0.590, 0.758, 3.544, 8.279] | 2.935 [1.787, 2.279, 4.271, 6.450] | 7.684 [1.977, 5.898, 10.898, 18.121] |
| paced/wire_bytes_per_request | bytes | 520.000 [520.000, 520.000, 520.000, 520.000] | 683.330 [683.330, 683.330, 684.130, 684.580] | 683.330 [683.330, 683.330, 684.130, 684.580] |
| paced/wire_frames_per_request | frames | 7.000 [7.000, 7.000, 7.000, 7.000] | 10.015 [10.015, 10.015, 10.025, 10.030] | 10.015 [10.015, 10.015, 10.025, 10.030] |
| boot_to_first_reply_ns | s | 1.917 [1.836, 1.876, 1.984, 2.070] | 2.137 [2.046, 2.086, 2.223, 2.415] | 2.160 [2.083, 2.114, 2.361, 2.552] |
| guest_ram_bytes | MiB | 10.000 [10.000, 10.000, 10.000, 10.000] | 114.000 [108.000, 112.000, 116.000, 118.000] | 120.000 [114.000, 118.000, 122.000, 128.000] |
| qemu_peak_rss_bytes | MiB | 65.004 [62.934, 64.887, 65.117, 65.191] | 241.629 [235.402, 241.266, 243.812, 247.426] | 249.383 [243.066, 247.188, 251.578, 257.668] |

### POSITRON over each Linux arm

Geometric mean of the per-block ratios with its 95% bootstrap interval. Below 1 means POSITRON's value is smaller.

| Metric | role | over `linux` | over `linux-tuned` |
|---|---|---|---|
| sequential/p50_ns | primary | 0.290 [0.285, 0.296] better | 0.325 [0.312, 0.338] better |
| sequential/p99_ns | primary | 0.259 [0.237, 0.282] better | 0.178 [0.152, 0.209] better |
| sequential/cpu_ns_per_request | primary | 0.485 [0.474, 0.499] better | 0.173 [0.166, 0.181] better |
| sequential/mean_ns | reported | 0.286 [0.280, 0.293] better | 0.301 [0.290, 0.312] better |
| sequential/p95_ns | reported | 0.256 [0.247, 0.265] better | 0.260 [0.245, 0.276] better |
| sequential/max_ns | reported | 0.358 [0.266, 0.492] better | 0.097 [0.074, 0.130] better |
| sequential/wire_bytes_per_request | reported | 0.762 [0.762, 0.762] better | 0.762 [0.762, 0.762] better |
| sequential/wire_frames_per_request | reported | 0.700 [0.700, 0.700] better | 0.700 [0.700, 0.700] better |
| paced/p50_ns | primary | 0.290 [0.268, 0.315] better | 0.398 [0.366, 0.435] better |
| paced/p99_ns | primary | 0.424 [0.363, 0.512] better | 0.180 [0.147, 0.221] better |
| paced/cpu_ns_per_request | primary | 12.794 [12.280, 13.302] worse | 0.743 [0.742, 0.744] better |
| paced/mean_ns | reported | 0.322 [0.300, 0.346] better | 0.358 [0.334, 0.386] better |
| paced/p95_ns | reported | 0.390 [0.350, 0.447] better | 0.331 [0.289, 0.382] better |
| paced/max_ns | reported | 0.506 [0.383, 0.673] better | 0.215 [0.160, 0.295] better |
| paced/wire_bytes_per_request | reported | 0.761 [0.761, 0.761] better | 0.761 [0.760, 0.761] better |
| paced/wire_frames_per_request | reported | 0.699 [0.699, 0.699] better | 0.699 [0.698, 0.699] better |
| boot_to_first_reply_ns | reported | 0.894 [0.882, 0.905] better | 0.865 [0.850, 0.879] better |
| guest_ram_bytes | reported | 0.088 [0.087, 0.089] better | 0.083 [0.082, 0.084] better |
| qemu_peak_rss_bytes | reported | 0.267 [0.266, 0.269] better | 0.260 [0.259, 0.261] better |

### Decision

- overhead: **undetermined** (trade-off)
  - against linux: better on ['paced/p50_ns', 'paced/p99_ns', 'sequential/cpu_ns_per_request', 'sequential/p50_ns', 'sequential/p99_ns'], worse on ['paced/cpu_ns_per_request'], unresolved on nothing
- simplicity: **undetermined** (the accountings disagree)
  - against linux: at or below 0.5 on ['loaded_bytes_machine', 'executed_bytes_machine'], not on ['loaded_bytes_machine_construction']
  - against linux-tuned: at or below 0.5 on ['loaded_bytes_machine', 'executed_bytes_machine'], not on ['loaded_bytes_machine_construction']
- criterion 3 as written: **undetermined**

### Emulator CPU by thread name

Median number of host CPUs held over the window, across the arm's valid trials, summed over the threads of each name. Reported only.

| Arm | window | `qemu-system-ris` |
|---|---|---:|
| `positron` | sequential | 2.48 |
| `positron` | paced | 2.98 |
| `linux` | sequential | 1.46 |
| `linux` | paced | 0.23 |
| `linux-tuned` | sequential | 4.08 |
| `linux-tuned` | paced | 4.01 |

### Simplicity counts

| Count | `positron` | `linux` | `linux-tuned` | POSITRON / `linux` | POSITRON / `linux-tuned` |
|---|---:|---:|---:|---:|---:|
| loaded_bytes_machine | 57,116 | 31,555,966 | 31,560,248 | 0.0018 | 0.0018 |
| loaded_bytes_machine_construction | 22,190,021 | 31,555,966 | 31,560,248 | 0.7032 | 0.7031 |
| executed_bytes_machine | 19,926 | 1,275,016 | 1,276,538 | 0.0156 | 0.0156 |
| components: loaded_images (reported) | 3 | 7 | 7 | | |
| components: upstream_projects (reported) | 10 | 3 | 3 | | |

### Loaded images

| Arm | Image | Project | Rule | Loaded bytes | File bytes |
|---|---|---|---|---:|---:|
| `positron` | gate | this repository | ELF PT_LOAD file bytes | 32,768 | 83,512 |
| `positron` | virtio-net | this repository | ELF PT_LOAD file bytes | 3,022 | 25,544 |
| `positron` | http | this repository plus linked crates | ELF PT_LOAD file bytes | 21,326 | 60,064 |
| `linux` | OpenSBI fw_dynamic | OpenSBI | firmware binary file | 273,472 | 273,472 |
| `linux` | Linux kernel Image | Linux | flat image file (not compressed) | 31,172,608 | 31,172,608 |
| `linux` | modules/failover.ko | Linux | SHF_ALLOC non-NOBITS section bytes | 5,663 | 53,390 |
| `linux` | modules/net_failover.ko | Linux | SHF_ALLOC non-NOBITS section bytes | 12,041 | 107,320 |
| `linux` | modules/virtio_mmio.ko | Linux | SHF_ALLOC non-NOBITS section bytes | 10,402 | 106,320 |
| `linux` | modules/virtio_net.ko | Linux | SHF_ALLOC non-NOBITS section bytes | 79,712 | 928,584 |
| `linux` | /server (PID 1) | this repository | ELF PT_LOAD file bytes | 2,068 | 7,112 |
| `linux-tuned` | OpenSBI fw_dynamic | OpenSBI | firmware binary file | 273,472 | 273,472 |
| `linux-tuned` | Linux kernel Image | Linux | flat image file (not compressed) | 31,172,608 | 31,172,608 |
| `linux-tuned` | modules/failover.ko | Linux | SHF_ALLOC non-NOBITS section bytes | 5,663 | 53,390 |
| `linux-tuned` | modules/net_failover.ko | Linux | SHF_ALLOC non-NOBITS section bytes | 12,041 | 107,320 |
| `linux-tuned` | modules/virtio_mmio.ko | Linux | SHF_ALLOC non-NOBITS section bytes | 10,402 | 106,320 |
| `linux-tuned` | modules/virtio_net.ko | Linux | SHF_ALLOC non-NOBITS section bytes | 79,712 | 928,584 |
| `linux-tuned` | /server (PID 1) | this repository | ELF PT_LOAD file bytes | 6,350 | 13,576 |

### Executed instruction bytes by region

| Arm | Region | Distinct instruction bytes |
|---|---|---:|
| `positron` | gate | 7,176 |
| `positron` | http | 11,098 |
| `positron` | reset ROM | 24 |
| `positron` | virtio-net | 1,628 |
| `positron` | **total** (6,554 instructions) | **19,926** |
| `linux` | OpenSBI (M-mode, physical) | 45,100 |
| `linux` | kernel before paging (physical) | 6,286 |
| `linux` | kernel image | 1,209,602 |
| `linux` | kernel modules | 12,464 |
| `linux` | reset ROM | 24 |
| `linux` | user: /server | 1,540 |
| `linux` | **total** (433,330 instructions) | **1,275,016** |
| `linux-tuned` | OpenSBI (M-mode, physical) | 44,644 |
| `linux-tuned` | kernel before paging (physical) | 6,290 |
| `linux-tuned` | kernel image | 1,210,068 |
| `linux-tuned` | kernel modules | 12,476 |
| `linux-tuned` | reset ROM | 24 |
| `linux-tuned` | user: /server | 3,036 |
| `linux-tuned` | **total** (434,139 instructions) | **1,276,538** |

### Host software the POSITRON bring-up loads

| Part | Bytes |
|---|---:|
| 27 repository Python modules (source) | 369,428 |
| 98 standard-library modules (source) | 2,623,575 |
| 3 other Python modules (source) | 15,806 |
| CPython 3.14.4 executable and 13 mapped shared objects | 19,124,096 |
| **total** | **22,132,905** |

### Source lines (reported, not scored)

| Component | Project | Counted lines | Note |
|---|---|---:|---|
| gate | this repository | 3,339 | gate/src |
| virtio-net | this repository | 691 | recipes/virtio-net/src |
| http | this repository | 354 | workloads/http/src |
| bitflags 1.3.2 | crate bitflags | 404 | whole crate source; features compiled out are still counted |
| byteorder 1.5.0 | crate byteorder | 1,089 | whole crate source; features compiled out are still counted |
| cfg-if 1.0.4 | crate cfg-if | 46 | whole crate source; features compiled out are still counted |
| hash32 0.3.1 | crate hash32 | 248 | whole crate source; features compiled out are still counted |
| heapless 0.9.3 | crate heapless | 7,829 | whole crate source; features compiled out are still counted |
| managed 0.8.0 | crate managed | 792 | whole crate source; features compiled out are still counted |
| smoltcp 0.13.1 | crate smoltcp | 35,071 | whole crate source; features compiled out are still counted |
| stable_deref_trait 1.2.1 | crate stable_deref_trait | 68 | whole crate source; features compiled out are still counted |
| Rust core and compiler_builtins | Rust standard library | not counted | linked into each image; not counted |
