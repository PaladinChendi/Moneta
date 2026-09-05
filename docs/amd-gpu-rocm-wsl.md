# 在 WSL 上用 AMD GPU 跑 PDF 解析（ROCm + librocdxg）

本文记录本仓库 PDF 摄取链路从 CPU 切到 AMD GPU 的完整过程：为什么必须这么做、每一步在解决什么、
以及实际踩到的 8 个坑与对应解法。目标读者是要在 AMD 卡 + WSL 上复现这套环境的人。

实施日期：2026-09-04。实测机器：

| 项 | 值 |
| --- | --- |
| GPU | AMD Radeon RX 7900 XT（gfx1100 / RDNA3，20 GiB） |
| Windows 驱动 | AMD Software 26.3.1（2026-03-09） |
| 宿主 | Windows 11 build 26200 |
| WSL 发行版 | Ubuntu 26.04 LTS |
| Python | 3.14.4（系统 `python3`，非 venv） |
| ROCm | 7.2（由 PyTorch 轮子自带）+ librocdxg 1.2.2 |

---

## 1. 问题：为什么之前全在 CPU 上跑

本仓库的 PDF 摄取全部走 docling，其中三个阶段是 torch 推理：

- 版面模型 LayoutModel
- 表格模型 TableFormer（`finskit/fins/docling_export.py` 固定用 `accurate` 模式）
- OCR

docling 用 `docling.utils.accelerator_utils.decide_device()` 选设备，判据是
`torch.backends.cuda.is_built() and torch.cuda.is_available()`。原环境装的是 **`torch 2.14.0+cu130`**
（NVIDIA CUDA 构建），在 AMD 卡上 `torch.cuda.is_available()` 恒为 `False`，于是 `decide_device()`
一律回落 `cpu` —— 三个模型全在 CPU 上跑。**这不是配置问题，是装错了 torch 构建。**

## 2. 关键认知：为什么"AMD 就得用 cuda 这个设备名"

ROCm 版 PyTorch 用 **HIP 冒充 CUDA API**：`torch.version.hip` 有值、`torch.version.cuda` 为 `None`，
但 `torch.cuda.is_available()` 返回 `True`，设备字符串仍是 `cuda:0`。

推论：`finskit/runtime/docling_runtime.py` 里 `auto/cpu/cuda/mps/xpu` 的设备白名单
**不需要新增 `rocm` 之类的取值**，`FINSKIT_DOCLING_DEVICE` 保持默认 `auto` 即可（会被解析成 `cuda:0`）。
换句话说，切到 AMD GPU 在本仓库这一侧是**零代码改动**的。

## 3. 关键认知：为什么不需要装整套 ROCm，也不需要新建发行版

最初以为 Ubuntu 26.04 走不通，因为 `repo.radeon.com` 只有 `jammy`(22.04) 和 `noble`(24.04) 仓库，
`amdgpu-install` 装不了。这个前提是错的，实测拆解如下：

**(1) PyTorch 的 ROCm 轮子自带整套 ROCm 用户态。** 解开
`torch-2.14.0+rocm7.2-cp314-...whl`（5.8 GiB）的包内清单可见：

```
torch/lib/libhsa-runtime64.so   ← ROCr 运行时
torch/lib/libamdhip64.so        ← HIP
torch/lib/libMIOpen.so
torch/lib/librocblas.so
torch/lib/libhipblaslt.so
（没有 libhsakmt）               ← 唯一缺口
```

**(2) 缺的 `libhsakmt`（内核 thunk）在 WSL 上由 `librocdxg` 顶替。** ROCm ≥ 7.1 的 ROCr 检测到
WSL 环境后会 `dlopen librocdxg.so`，链路是：

```
torch (ROCr / HIP / MIOpen …)
        ↓ dlopen
librocdxg.so          （/opt/rocm/lib，MIT 开源，AMD 官方发布）
        ↓
libdxcore.so          （/usr/lib/wsl/lib，微软随 WSL 提供，本机已有）
        ↓
/dev/dxg              （WSL GPU 设备节点，本机已有）
        ↓
Windows 显卡驱动
```

**(3) `librocdxg` 与发行版无关。** 官方 `rocdxg-roct_1.2.2_amd64.deb` 只有 185 KB，
`dpkg-deb -I` 显示**零 Depends**，`readelf -d` 显示只 NEEDED
`libstdc++.so.6 / libm.so.6 / libc.so.6 / libgcc_s.so.1`。它的 README 兼容矩阵**明确列出
Ubuntu 26.04 LTS**，支持 GPU 列表**明确列出 AMD Radeon RX 7900 XT**（rocdxg 1.2.0 / ROCm 7.2.x 行）。

**结论：整件事只需要两步 —— 装一个 486 KB 的 `librocdxg` + 把 torch 换成 ROCm 构建。
apt 里一个 ROCm 包都不用装，也不用新建 24.04 发行版。**

## 4. 关键认知：OCR 为什么会跟着一起上 GPU

docling 2.125 的 OCR 引擎自动选择链在 `docling/models/stages/ocr/auto_ocr_model.py`：

```
ocrmac(macOS) → nemotron(Linux) → rapidocr + onnxruntime → easyocr → rapidocr + torch
```

本机只装了 `rapidocr`，没装 `nemotron_ocr` / `onnxruntime` / `easyocr`，所以命中**最后一档
rapidocr + torch**；而 `rapid_ocr_model.py` 会把 `EngineConfig.torch.use_cuda` 设成
`"cuda" in decide_device(...)`。因此换成 ROCm torch 之后，OCR 也自动跑在 GPU 上，
且 rapidocr 默认语言是 `chinese`，对 A 股 / 港股年报友好。

> ⚠️ **不要装 `onnxruntime` / `easyocr` / `nemotron_ocr`。** 任何一个装上都会在选择链里排到
> rapidocr+torch 之前：`onnxruntime` 在 Linux 上没有 ROCm EP，OCR 会**静默退回 CPU**；
> `easyocr` 的默认语言是 `['fr','de','es','en']`，对中文年报是负优化。

---

## 5. 复现步骤

### 5.1 安装 librocdxg

```bash
curl -sLO https://github.com/ROCm/librocdxg/releases/download/v1.2.2/rocdxg-roct_1.2.2_amd64.deb
dpkg -i rocdxg-roct_1.2.2_amd64.deb
ldconfig          # 必须，否则 ROCr 报 "Cannot load librocdxg.so"
```

装完检查：`ldconfig -p | grep rocdxg` 应能看到 `/opt/rocm/lib/librocdxg.so`。

> 也可以源码编译（`git clone https://github.com/ROCm/librocdxg`，`cmake .. -DWIN_SDK="<Windows SDK>/shared"`），
> 但需要在 Windows 侧装 Windows SDK 才能拿到 d3dkmt 头文件，产物与上面这个 deb 相同，不值得。
> 注意 `ROCm/librocdxg` 仓库已标记 deprecated，源码迁入
> `ROCm/rocm-systems/projects/rocr-runtime/libhsakmt/src/dxg`；对 ROCm 7.2.x 仍应使用 librocdxg 的 v1.2.x。

### 5.2 换成 ROCm 版 PyTorch

```bash
pip install --break-system-packages --resume-retries 20 \
    --index-url https://download.pytorch.org/whl/rocm7.2 \
    torch==2.14.0+rocm7.2 torchvision==0.29.0+rocm7.2
```

约 5.8 GiB 下载。版本号与原来的 cu130 版完全一致（2.14.0 / 0.29.0），是干净的平替。

### 5.3 环境变量（三条缺一不可）

写进 `~/.bashrc`，**必须放在「非交互 shell 直接 return」守卫之前**（见 6.7）：

```bash
export HSA_ENABLE_DXG_DETECTION=1                       # ROCm < 7.13 必须，否则 ROCr 不走 WSL/DXG 分支
export LD_LIBRARY_PATH=/opt/rocm/lib:$LD_LIBRARY_PATH   # 让 ROCr 找得到 librocdxg.so
export ROCPROFILER_REGISTER_ENABLED=0                   # WSL 无 /sys/class/kfd，rocprofiler 枚举失败会 abort 掉进程
```

### 5.4 验证

```bash
python3 -c "import torch; print(torch.__version__, torch.version.hip, torch.cuda.is_available(), torch.cuda.get_device_name(0))"
# 期望：2.14.0+rocm7.2 7.2.53211 True AMD Radeon RX 7900 XT
```

---

## 6. 实际踩到的坑与解法

按遇到的顺序。前 5 个是安装过程的，后 3 个是环境本身的。

### 6.1 pip 拒绝写系统 Python（PEP 668）

```
error: externally-managed-environment
```

解：加 `--break-system-packages`（本机 torch 本来就是这样装进 `dist-packages` 的），或改用 venv。

### 6.2 5.8 GiB 下载中断，pip 放弃

```
× Download failed after 6 attempts because not enough bytes were received (4166.8 MB/6224.9 MB)
note: This is an issue with network connectivity, not pip.
```

链路实测只有 ~1 MB/s 且会断流。解法两条，任选：

- `pip install --resume-retries 20 ...`（pip 25.1+ 支持，让 pip 自己续传）
- 或用 curl 手动续传后本地安装（服务端 `accept-ranges: bytes`，可续）：
  ```bash
  curl -L --retry 5 --retry-all-errors --connect-timeout 30 \
       --speed-limit 20480 --speed-time 30 -C - -o <文件名> <url>
  ```

### 6.3 curl 连接假死，永远不超时

第一版 curl 只写了 `--connect-timeout 30`，它**只管建连阶段**；连接建立后对端停发数据，curl 会
一直挂着（实测 45 秒 0 字节，进程还活着）。

解：加 `--speed-limit 20480 --speed-time 30` —— 传输速率低于 20 KB/s 持续 30 秒就主动断开，
配合外层循环重新续传。

### 6.4 下载文件放在 `/tmp`，WSL 一关就没

`findmnt /tmp` 显示 **`tmpfs`** —— 4.7 GiB 的 partial 文件实际存在**内存**里，
`wsl --shutdown`、重启、甚至 WSL 空闲自动回收都会让它连同断点一起消失。

解：大文件下载目标放到 ext4 上（`/root/...`、`~/...`），不要放 `/tmp`。

### 6.5 pip 拒绝非规范文件名的本地轮子

用 curl 下载时自己起了个短名字 `torch_rocm72.whl`，安装报：

```
ERROR: Invalid wheel filename (wrong number of parts): 'torch_rocm72'
```

解：本地轮子必须保留官方规范文件名，即
`torch-2.14.0+rocm7.2-cp314-cp314-manylinux_2_28_x86_64.whl`。

### 6.6 rocprofiler 在 WSL 上直接 abort 掉整个进程 ⚠️ 最关键的一个

装好之后 `import torch; torch.cuda.is_available()` 直接崩溃（不是异常，是进程 abort）：

```
W agent.cpp:608] sysfs nodes path '/sys/class/kfd/kfd/topology/nodes' does not exist
F agent.cpp:1093] Found 0 rocprofiler agents and 2 HSA agents.
    HSA agents contained 2 internal node ids not found by rocprofiler: 0, 1
    @ ... c10::cuda::device_count()
```

注意 `Found ... 2 HSA agents` —— **HSA 其实已经通过 librocdxg 成功枚举到了 CPU + GPU 两个 agent，
链路是好的**；崩的是 rocprofiler：它去读 WSL 上不存在的 `/sys/class/kfd/...`，拿到 0 个 agent 后
用 glog 的 `F`（FATAL）级别直接终止进程。这正是 librocdxg README 里
"Debugging/Profiling: ROCm-profiler, Debugger are not supported" 的具体表现。

解：`export ROCPROFILER_REGISTER_ENABLED=0`（该开关名可从
`strings torch/lib/librocprofiler-register.so` 里找到）。设上之后一次通过。

### 6.7 环境变量写进 `~/.bashrc` 末尾不生效

Ubuntu 默认 `~/.bashrc` 第 6 行就有：

```bash
# If not running interactively, don't do anything
[ -z "$PS1" ] && return
```

追加在文件**末尾**的 export 在非交互 shell（`bash -lc`、脚本、各种被调起的进程）里永远执行不到，
表现为 `RuntimeError: No CUDA GPUs are available`。

解：把 export 块放在这个守卫**之前**。验证两种 shell 都要过：

```bash
bash -lc 'python3 -c "import torch; print(torch.cuda.is_available())"'   # 登录 shell
bash -ic 'python3 -c "import torch; print(torch.cuda.is_available())"'   # 交互 shell
```

### 6.8 librocdxg 装完没刷新 ld 缓存

对应 librocdxg issue #46。表现：

```
Cannot load librocdxg.so, failed:librocdxg.so: cannot open shared object file
GetExportAddress failed: ... libhsa-runtime64.so.1: undefined symbol: hsaKmtOpenKFD
```

解：`ldconfig`；venv/pip 场景另加 `export LD_LIBRARY_PATH=/opt/rocm/lib:$LD_LIBRARY_PATH`。

---

## 7. 实测结果

### 7.1 环境自检

```
torch      : 2.14.0+rocm7.2
hip        : 7.2.53211        cuda_build: None
available  : True
device     : AMD Radeon RX 7900 XT
vram       : 20.0 GiB
matmul 8192^3 : 0.0560s -> 19.6 TFLOPS (fp32)
```

### 7.2 真实年报端到端

输入：港股年报 PDF，481 页 / 3.9 MB（`HKEX-EPS_20260824_12295396_0.pdf`），
走仓库真实入口 `convert_pdf_bytes_to_docling_payload`，`FINSKIT_DOCLING_DEVICE` 未设（= `auto`）。

| 指标 | 值 |
| --- | --- |
| 总耗时 | **272.5 s（4 分 32 秒）** |
| 单页 | **0.57 s/page** |
| 峰值显存 | 4.06 GiB |
| 产出 | 5086 段文本 / 186 张表 / 38 张图 |
| 尝试链 | 首档 `docling-parse + auto` 命中，无回退 |
| 日志异常 | 3848 行日志中 0 处 error/traceback |

日志关键行：

```
Docling 转换尝试链装配完成: platform=unix resolved_device=auto total_attempts=4
    chain=[('docling-parse','auto'), ('pypdfium2','auto'), ('docling-parse','cpu'), ('pypdfium2','cpu')]
[docling.utils.accelerator_utils] Accelerator device: 'cuda:0'        ← 出现 3 次（版面 / 表格 / OCR）
[docling.models.stages.ocr.auto_ocr_model] Auto OCR model selected rapidocr with torch.
Docling 转换尝试成功: attempt=1/4 backend=docling-parse device=auto
```

> 未做 CPU 侧对照实验，因此本文**不给出加速倍数**，只有 GPU 侧的 0.57 s/page 实测值。

---

## 8. 配套的仓库改动

`finskit/runtime/docling_runtime.py` 的转换尝试链改为「设备 × backend」笛卡尔积：
设备序为 `[resolved]`，且当 `resolved` 不是 `cpu` 时追加一档 `cpu`。

改这里的原因与 ROCm 直接相关：原实现只在 `resolved == auto` 时才追加 CPU 兜底，
一旦显式设 `FINSKIT_DOCLING_DEVICE=cuda`（ROCm 场景很容易这么设），加速器抛异常时
**没有任何 CPU 兜底**，整份 PDF 直接判失败。链长因此从 2~3 变为 4，且是严格超集，不删任何既有尝试。

边界：兜底只对 **Python 层可捕获的异常**生效。GPU 驱动级段错误、C++ 层崩溃直接杀进程时无法回退，
此时的逃生口是 `FINSKIT_DOCLING_DEVICE=cpu`。

测试见 `tests/test_docling_runtime_device_chain.py`。

---

## 9. 故障排查对照表

| 现象 | 含义 | 处理 |
| --- | --- | --- |
| `F agent.cpp:1093] Found 0 rocprofiler agents` + 进程 abort | WSL 无 `/sys/class/kfd`，rocprofiler FATAL | `export ROCPROFILER_REGISTER_ENABLED=0` |
| `Cannot load librocdxg.so` | ld 缓存/路径 | `ldconfig`；`export LD_LIBRARY_PATH=/opt/rocm/lib:$LD_LIBRARY_PATH` |
| `undefined symbol: hsaKmtOpenKFD` | ROCr 没走 DXG 分支 | 确认 `HSA_ENABLE_DXG_DETECTION=1` 已导出 |
| `RuntimeError: No CUDA GPUs are available` | 环境变量没进到该 shell | 检查 export 是否在 `~/.bashrc` 的非交互守卫之前 |
| `[ROCr/DXG] DxgAbiCheck: StructureSizes=...` | librocdxg 与 ROCr 版本不匹配 | 换 librocdxg v1.2.0（矩阵里与 7.2.x 直接配对的版本） |
| `torch.cuda.is_available()` 为 `False` 但无报错 | 装的是 cu/cpu 版 torch | `python3 -c "import torch;print(torch.version.hip)"`，为 `None` 即装错构建 |
| OCR 明显变慢 / 中文识别变差 | 选到了别的 OCR 引擎 | 查日志 `Auto OCR model selected ...`；卸掉 `onnxruntime`/`easyocr` |

## 10. 回滚

```bash
pip install --break-system-packages --index-url https://download.pytorch.org/whl/cu130 \
    torch==2.14.0 torchvision==0.29.0
```

或者不动环境，直接 `export FINSKIT_DOCLING_DEVICE=cpu` 让业务先跑起来。

## 11. 参考

- librocdxg（含 WSL 兼容矩阵与支持 GPU 列表）：https://github.com/ROCm/librocdxg
- librocdxg issue #46（venv 里 ldconfig 缓存问题）：https://github.com/ROCm/librocdxg/issues/46
- PyTorch ROCm 轮子索引：https://download.pytorch.org/whl/rocm7.2
- Use ROCm on Radeon and Ryzen：https://rocm.docs.amd.com/projects/radeon-ryzen/en/latest/index.html
