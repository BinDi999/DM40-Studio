# DM40 Studio 深度使用手册与排错指南

本手册面向首次接触正点原子 DM40 + `opendm40` + AI MCP 的用户，提供从**刷机、备份、驱动安装、无线蓝牙、日常排错**到 **HTTP API 二次开发**的完整保姆级说明。

---

## 一、刷入 `opendm40` 开源固件与出厂校准备份

> 刷机走正点原子原厂 Bootloader 的 U 盘升级通道，**仅更新应用区，不触碰原厂 Bootloader 与 `0x080C0000` 出厂校准分区**。镜像校验不通过会被原厂加载器直接拒绝，不会变砖。

### 1.1 刷前准备
1. **拔掉全部表笔与示波器探头**；
2. 保证万用表电量在 **50% 以上**；
3. 准备一根**支持数据传输**的 Type-C 线，建议直插电脑主板后置 USB 口（避免劣质扩展坞掉盘）；
4. 下载对应固件：
   - 简体中文汉化版（推荐）：[OpenDM40-Chinese Releases](https://github.com/xingyan4117-sketch/OpenDM40-Chinese/releases)（下载 `opendm40-v0.4.x-zh.bin`）
   - 上游英文原版：[opendm40 Releases](https://github.com/opendm40/opendm40/releases)（下载 `dm40_opendm40_v0.4.x.bin`）
   - 建议顺手在仓库下载一份正点原子官方原厂固件 `dm40_v_2_6.bin` 存到本地留底。

### 1.2 从原厂固件刷入步骤
1. DM40 开机，点击 **`设置 → 其他设置 → USB 连接`**（英文界面 `Settings → Other Settings → USB Connect`），插上 Type-C 线，电脑弹出卷标为 `ATK-DM40` 的虚拟 U 盘；
2. 将下载的固件拷贝到该 U 盘根目录：
   - ⚠️ **关键文件名规则**：原厂引导程序**只识别以 `dm40` 开头的文件名**！如果你刷的是中文版 `opendm40-v0.4.1-zh.bin`，拷贝到 U 盘时必须改名为 **`dm40fw.bin`**（或 `dm40_opendm40_zh.bin`）；
   - U 盘根目录内**只能有一个 `dm40*.bin` 文件**，原有的 `CONFIG.BIN` 和 `LOGO.JPG` 保持不动即可；
3. 在系统右下角**安全弹出 U 盘**，拔掉 USB 线，将 DM40 **关机后再开机**；
4. 开机后自动走升级进度条，**前 10~20 秒千万不要断电或关机**，完成后自动进入 `opendm40` 主界面（DM40A 也会自动解锁 60,000 计数、AC+DC、示波器/万用表/信号源并行及 SCPI 程控）。

### 1.3 ⚠️ 刷完后第一件事：备份本机独有出厂校准数据
进入 `opendm40` 后，直接用 Type-C 线连接电脑，电脑会挂载一个约 2 GB、卷标为 `DM40` 的只读虚拟磁盘（若 Windows 资源管理器未自动显示盘符，在 PowerShell 执行 `Update-HostStorageCache` 即可刷出）。

立刻将磁盘内的以下内容完整复制到电脑硬盘并长期保存：
- 整个 **`INFO/` 文件夹**：包含 `CALIB.BIN`（本机独有出厂校准参数）、`BOOTDATA.BIN`、`UID.BIN`、`OTP.BIN`、`OPTBYTES.BIN`、`ROMBOOT.BIN`、`LOADER.BIN` —— **每台表唯一，无法重建**；
- **`DEBUG/SPIFLASH.BIN`**（16 MB 外部 Flash 完整备份）。

> 如果你后续打算把 DM40-Studio 推送到自己的 Git 仓库，请务必确保备份目录在 `.gitignore` 中，**切勿公开上传自己的 `INFO/` 或 `SPIFLASH.BIN`**。

---

## 二、驱动配置（Windows / Linux / macOS）与蓝牙无线配对

### 2.1 Windows USB（USBTMC + WinUSB）
Windows 默认不给 USBTMC 接口（`VID_1209 & PID_D040` 的 `Interface 0`）分配通用驱动，需用 Zadig 绑定一次：
1. 下载 [Zadig](https://zadig.akeo.ie/) 并**右键以管理员身份运行**；
2. 菜单栏点击 **`Options` → 勾选 `List All Devices`**；
3. 在设备下拉列表中能看到两个同名设备：
   - ✅ **`DM40 multimeter (opendm40) (Interface 0)`** ← **只选这个！**
   - ❌ `DM40 multimeter (opendm40) (Interface 1)` ← **不要动！这是大容量存储虚拟 U 盘**
4. 目标驱动选择 **`WinUSB`**，点击 **`Install Driver`**，提示成功后关闭 Zadig 即可。

### 2.2 Linux USB 权限配置（udev）
创建 `/etc/udev/rules.d/99-opendm40.rules`：
```udev
SUBSYSTEM=="usb", ATTR{idVendor}=="1209", ATTR{idProduct}=="d040", MODE="0666"
```
重载规则后重插 USB 线：
```bash
sudo udevadm control --reload-rules && sudo udevadm trigger
```

### 2.3 Windows 蓝牙无线配置（Classic Bluetooth SPP）
`opendm40` 通过经典蓝牙串口（SPP）对外开放完整 SCPI 指令，适合远离电脑桌面或需要电气隔离的场景：
1. 在 DM40 上进入 **`设置 → 其他 → 蓝牙`**，设为 **`开`**；
2. 打开 Windows **`设置 → 蓝牙和其他设备 → 添加设备 → 蓝牙`**，配对 **`C-1-ATK-DM40-CALI`**；
3. 配对后 Windows 会在后台分配标准蓝牙串行端口（如 `COM15`）；
4. 启动 DM40 Studio 后，在页面顶栏下拉框选择：
   - **`🔄 自动 (USB/蓝牙)`**：平时插线走 60+ FPS 高速 USB，拔掉 USB 线自动无缝切换蓝牙无线；
   - **`📶 蓝牙无线 (COMxx)`**：强制走蓝牙（即便插着充电宝/充电器也能测试无线链路）。

---

## 三、随时无损刷回正点原子原厂固件

`opendm40` 状态下，虚拟 U 盘默认处于**只读模式**以防误删记录。如需升级新版或刷回原厂 V2.6：
1. 在表上进入 **`设置 → 其他 → USB 磁盘`**，将其改为 **`PC 可编辑`**；
2. **拔插一次 Type-C 线**让可写模式生效；
3. 将正点原子原厂固件（如 `dm40_v_2_6.bin`）复制到 `DM40` 盘根目录并命名为 **`DM40FW.BIN`**；
4. 在电脑上**安全弹出**该磁盘，表上会弹出确认框「**固件已接收，现在安装？**」；
5. 点击红色 **「是」**，等待约 20~25 秒自动重启即恢复原厂固件，出厂校准丝毫不受影响。

---

## 四、进阶功能使用技巧

### 4.1 电脑桌面快捷方式（Windows）
如果想在桌面放一个好看的独立快捷方式：
1. 右键项目根目录的 `启动DM40上位机.bat` → **发送到 → 桌面快捷方式**；
2. 右键桌面快捷方式 → **属性** → **更改图标** → 选中项目内的 `web\dm40.ico`，并将「运行方式」设为 **最小化**；
3. 以后双击即可无感后台拉起服务并打开大屏浏览器窗口（服务已运行时不会重复起进程）。

### 4.2 示波器高效操作（无需点“应用”按钮）
- **鼠标滚轮**：直接逐档缩放水平时基（`100 ns/div` ~ `50 s/div`）；
- **`Shift + 鼠标滚轮`**：直接逐档缩放垂直灵敏度（`2 mV/div` ~ `10 V/div`）；
- **点击画布最左侧 12% 区域**：把黄色触发电平线直接设到鼠标点击的电压高度；
- **鼠标悬停画布**：实时显示十字游标对应的时间 `t` 与电压 `V`；
- **点击「🎯 抓高清 10-bit (PNG+CSV)」**：自动暂停一次完整采集，读取 10-bit 高精度原始样点（USB 默认 4000 点，蓝牙自动限幅 2000 点），生成高对比度时域+FFT 频谱 PNG 图及 CSV 文件保存在 `captures/`。

### 4.3 功率计接线提醒
功率计模式需要**同时测量电压与电流**：
- 红/黑电压表笔并接在负载两端（插 `V/Ω` 与 `COM` 孔）；
- 电流表笔串接进负载回路（插 `A` 孔，支持最高 10 A）；
- 切到上位机「信号源 & 功率计」页选择耦合（`DC` / `AC` / `AC+DC`）并点击「刷新功率计」，即可读出有功功率 `P`、视在功率 `S`、无功功率 `Q`、功率因数 `PF`、电压电流有效值/直流值、电能 `Wh` 与分流器压降。

### 4.4 环境变量配置
| 环境变量 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `DM40_STUDIO_HOST` | `127.0.0.1` | 后端监听地址（如需局域网其他电脑/平板访问可设为 `0.0.0.0`） |
| `DM40_STUDIO_PORT` | `8400` | 后端 HTTP 端口 |
| `DM40_STUDIO_URL` | `http://127.0.0.1:8400` | 供 `dm40_mcp.py` 和 `dm40_cli.py` 连接共享中枢的地址 |

---

## 五、常见故障与错误码排查

| 现象 / 错误 | 原因分析 | 解决办法 |
| :--- | :--- | :--- |
| 提示 `未检测到 DM40 USBTMC 设备` | 未安装 WinUSB 驱动，或用了仅充电线 | 换数据线直插主板 USB 口；用 Zadig 给 **`Interface 0`** 装 `WinUSB` |
| 装完 Zadig 后 `DM40` 虚拟 U 盘消失了 | 误把 WinUSB 装到了 `Interface 1` | 设备管理器 → `Universal Serial Bus devices` → 卸载 `(Interface 1)` 并勾选删除驱动 → 拔插 USB 线恢复 |
| 拷固件报 `0x80070013`（写保护） | `opendm40` 虚拟盘默认只读 | 表上 `设置 → 其他 → USB 磁盘` 改为 `PC 可编辑`，然后**拔插一次 USB 线** |
| 拷固件报 `0x8007045D`（I/O 错误） | 表内正在记录日志/存截图或 USB 线不稳定 | 停止记录并回到主菜单，直插主板 USB 口重试 |
| 蓝牙提示连接超时 / 信号灯超时 | 表上未开蓝牙、未配对，或刚断开尚未释放 RFCOMM | 确认已配对 `C-1-ATK-DM40-CALI` 且表已开机开蓝牙；断开后等 1 秒再切回蓝牙 |
| 通断档真机响了但电脑没声音 | 浏览器阻止自动播放音频，或门限过低 | 点击页面任意位置或点右侧「🔔 试音」解锁音频；确认「🔊 电脑蜂鸣」开启，门限默认 `67 Ω` |
| 测大电容（50~600 µF）或高阻跳数 | 笔记本电源适配器经 USB 引入工频纹波 | 拔掉 USB 线，改用 **蓝牙无线模式** 即可恢复极稳读数 |
| 8400 端口被占用 | 本地已有其他服务占用 8400 | 设置 `DM40_STUDIO_PORT=8401` 和 `DM40_STUDIO_URL=http://127.0.0.1:8401` |

---

## 六、HTTP REST API 参考（二次开发 / 自动化测试）

DM40 Studio 运行后在 `http://127.0.0.1:8400` 暴露完整 JSON REST API，你可以直接用 Python、Node.js、LabVIEW 或 Home Assistant 调用（且与大屏页面、AI MCP 共享并发锁，零冲突）：

| 方法 & 路径 | 说明 | 请求示例（JSON） |
| :--- | :--- | :--- |
| `GET /api/health` | 服务健康状态、当前传输模式、动态 MCP 配置 | — |
| `GET /api/connection` | 列出 USB 状态与自动发现的蓝牙 COM 口 | — |
| `POST /api/connection` | 热切换连接模式 | `{"mode": "auto" \| "usb" \| "bt"}` |
| `GET /api/status` | 完整仪表状态（型号、档位、读数、温度、告警） | — |
| `GET /api/dmm/poll` | 超低延迟万用表轮询（含硬件 MIN/MAX/AVG） | — |
| `POST /api/dmm/mode` | 非阻塞即时切档（~30 ms） | `{"mode": "VDC", "range_val": "6"}` |
| `POST /api/dmm/read` | 当前档位单次/多次采样统计 | `{"samples": 10, "interval_s": 0.2}` |
| `POST /api/dmm/measure` | 切档并等待稳定读数 | `{"mode": "RES", "samples": 3}` |
| `POST /api/dmm/range` | 切换当前档位量程 | `{"range": "AUTO" \| "6" \| "60"}` |
| `POST /api/dmm/rate` | 设置 ADC 速率 | `{"rate": "SLOW" \| "MED" \| "FAST"}` |
| `GET / POST /api/dmm/control` | 读取/控制 AutoHold、滤波、统计、限值、音量、双轨、保险丝自检 | `{"smooth": true, "beep_volume": 50}` |
| `POST /api/page/switch` | 实体表翻页（仅 USB） | `{"page": "dmm" \| "scope" \| "gen" \| "combined"}` |
| `GET /api/scope/live?fft=1` | 单次往返高速 400 点示波器波形 + 实时 FFT | — |
| `POST /api/scope/configure` | 配置示波器水平/垂直/耦合/触发/运行状态 | `{"timebase_s_div": 0.001, "v_div": 0.5, "coupling": "AC"}` |
| `POST /api/scope/capture` | 抓取 10-bit 完整波形并导出 PNG + CSV | `{"source_mode": "record", "max_points": 4000}` |
| `GET / POST /api/generator/status`, `/set` | 读取/设置内置信号发生器 | `{"waveform": "SQU", "freq_hz": 1000, "vpp": 3, "output_on": true}` |
| `POST /api/power/read` | 读取功率计全部 13 项参数 | `{"coupling": "DC"}` |
| `POST /api/decode` | UART / Modbus RTU / DALI 解码 | `{"protocol": "UART", "baud": "AUTO"}` |
| `POST /api/scpi` | 透传任意原生 SCPI 指令 | `{"command": "*IDN?", "is_query": true}` |
| `GET /api/lcd/stream` | 真机 480×320 MJPEG 实时投屏流（仅 USB） | — |
| `POST /api/touch/tap`, `/drag`, `/swipe`, `/key` | 远程模拟触摸与实体侧键（仅 USB） | `{"key": "AUTO"}` |
| `GET /api/logs?since=0` | 读取实时 AI 协同与操控审计日志 | — |
