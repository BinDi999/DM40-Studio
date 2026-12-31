# DM40 Studio

**正点原子 DM40A / DM40B / DM40C 高刷大屏上位机、真机同步控制台 & AI (MCP) 并发协同工作站**  
*High-FPS PC Upper Computer, Live Hardware Controller & AI MCP Server for Alientek DM40 (`opendm40`) over USB & Bluetooth*

![License: MIT](https://img.shields.io/badge/License-MIT-cyan.svg)
![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-blue.svg)
![Firmware: opendm40](https://img.shields.io/badge/Firmware-opendm40%20v0.4.x-orange.svg)
![Transport: USB + Bluetooth](https://img.shields.io/badge/Transport-USBTMC%20%2B%20Bluetooth%20SPP-green.svg)
![AI Ready: MCP](https://img.shields.io/badge/AI%20Ready-MCP%20Server%20(10%20Tools)-purple.svg)

> **核心亮点**：把百元级手持三合一表变成 **60 FPS 桌面级大屏仪器 + 可被 AI 直接指挥的自动化测试工作站**——上位机打开着，后台 AI（Antigravity / Claude Code / Cursor）照样同时测电压、抓波形、做 FFT、控信号源，**零 USB/串口冲突**；拔掉数据线还能自动无缝切到**蓝牙无线隔离模式**！

![DM40 Studio 界面预览](assets/preview.png)

## 目录

- [功能特性一览](#功能特性一览)
- [USB 有线 vs 蓝牙无线能力对比](#usb-有线-vs-蓝牙无线能力对比)
- [5 分钟快速上手](#5-分钟快速上手)
- [上位机操作与快捷键说明](#上位机操作与快捷键说明)
- [接入 AI（Antigravity / Claude Code / Cursor）](#接入-aiantigravity--claude-code--cursor)
- [命令行工具（CLI）](#命令行工具cli)
- [项目结构](#项目结构)
- [常见问题速查（FAQ）](#常见问题速查faq)
- [电气安全警告](#电气安全警告)
- [详细手册与二次开发](#详细手册与二次开发)

---

## 功能特性一览

1. **60 FPS 丝滑原生仪器大屏（万用表控制台）**
   - 复刻正点原子真机视觉：巨型高对比橙色主数字 + 右侧上下堆叠耦合符号与单位（`⎓ / ~ / ⎓~`）；
   - 60 FPS 平滑模拟指针条 + 真机硬件 `MIN / AVG / MAX` 统计 + 可悬停查值的矢量趋势图（支持一键导出 CSV）；
   - **三种大屏视图自由切换**：`⚡ 丝滑原生大屏`、`🔀 万用表+示波器同屏`（自动开启真机双轨并行供电）、`📺 真机 LCD 遥控`（按需开启 480×320 RGB666 双通道隔行投屏 + 鼠标点击/拖拽触控 + 全屏模式 + 4 个实体侧键）。
2. **全面同步操控真实万用表**
   - 14 档测量功能即时非阻塞切换（~30 ms）、自动匹配当前档位的动态量程条、ADC 三档采样率（慢 2.5/s、中 5/s、快 10/s）；
   - 支持真机 `HOLD` / `AutoHold` / `Δ REL 归零` / `滤波平滑` / `硬件统计` / `双轨并行` / `保险丝自检` / `真机蜂鸣器音量 (0~100%)` / `上下限报警`；
   - **画面自动联动（🔗 联动）**：电脑端切到「示波器 / 万用表 / 组合视图 / 信号源」时，实体万用表屏幕自动同步翻到对应页面（可一键开关）。
3. **50~70 FPS 示波器工作站 + 实时 FFT + 协议解码**
   - USB 下单帧读波高达 **50~70 FPS**，蓝牙无线下 **10~16 FPS**，零延迟即时旋钮控制；
   - 支持**鼠标滚轮调时基、`Shift+滚轮` 调 V/div、点击左边缘直接设触发电平、悬停十字游标读数**；
   - 一键抓取 10-bit 完整存储深度波形，自动计算 `Vpp / Vrms / Vavg / 纹波 AC-RMS / FFT 主频`，同时保存暗黑风格高颜值 PNG 图与原始 CSV；
   - 内置 **UART / Modbus RTU（含 CRC 校验识别）/ DALI** 协议解码。
4. **电脑端同步蜂鸣器（Web Audio 零延迟）**
   - 通断蜂鸣档（`•)))`）电阻低于门限（默认 `67 Ω`，与 `opendm40` 硬件一致，支持页面自定义）时，电脑扬声器同步发出清脆 **2700 Hz 蜂鸣长音**，大屏数字高亮翠绿并弹出 `🔊 导通 SHORT`；
   - 二极管档（`▶|`）短路长鸣、正常正向压降（`0.022~0.85 V`）短“滴”一声确认；插错孔/过载发出双音警报。
5. **USB 有线 + 蓝牙无线双模无缝切换**
   - 顶栏一键选择 **`🔄 自动（USB 优先，拔线切蓝牙）`** / **`🔌 USB 有线`** / **`📶 蓝牙无线`**；
   - 自动通过 Windows 注册表匹配 DM40 专属蓝牙串口（`C-1-ATK-DM40-CALI`），无需手动查 COM 口；离桌或测不便共地电路时拔线即享**天然电气隔离**。
6. **后台 AI (MCP) 并发共享中枢**
   - 内置标准 MCP Server（`dm40_mcp.py`，共 10 个工具），支持 **Antigravity / Claude Code / Cursor**；
   - 上位机运行在 `127.0.0.1:8400` 时，MCP 和 CLI 自动代理共享同一设备连接（<10 ms 优先插队，**绝不报 USB/串口被占用**），AI 每次操作都会实时记录到上位机的「AI 协同日志」；上位机未开启时自动直连设备。

---

## USB 有线 vs 蓝牙无线能力对比

| 能力项 | 🔌 USB 有线（USBTMC） | 📶 蓝牙无线（Classic SPP） |
| :--- | :---: | :---: |
| 万用表实时刷新 & 电脑同步蜂鸣 | ✅ ~20~40 Hz | ✅ ~15~35 Hz |
| 示波器实时大屏波形 + FFT | ✅ **50~70 FPS** | ✅ **10~16 FPS** |
| 高清 10-bit 抓波导出 PNG + CSV | ✅ 支持（最高 MAX 完整深度） | ✅ 支持（自动安全限幅 ≤2000 点） |
| 信号发生器 / 功率计 / UART & Modbus 解码 | ✅ 全支持 | ✅ 全支持 |
| 后台 AI (MCP) & CLI 并发调用 | ✅ 全支持 | ✅ 全支持 |
| 真机 LCD 480×320 投屏 / 模拟触屏 / 自动翻页联动 | ✅ 支持 | ❌ 固件安全限制（USB 专属） |
| 电气隔离（测浮地/不便插线电路） | ⚠️ 需外加 USB 隔离器 | ✅ **天然电池隔离，极安全** |

---

## 5 分钟快速上手

> 完整图文级踩坑指南（含刷机细节、回退原厂、Linux/macOS 权限、错误码排查）请参阅 **[📖 详细使用手册 GUIDE.md](GUIDE.md)**。

### 第 1 步：给 DM40 刷入 `opendm40` 开源固件
DM40 原厂固件不开放电脑实时 SCPI 协议，需先刷入开源固件（走原厂升级通道，**不改动 Bootloader 与出厂校准区，随时可无损刷回原厂**）：
- 简体中文汉化版（推荐）：[OpenDM40-Chinese Releases](https://github.com/xingyan4117-sketch/OpenDM40-Chinese/releases)
- 上游英文原版：[opendm40/opendm40 Releases](https://github.com/opendm40/opendm40/releases)

**简明刷机流程**：
1. 拔掉所有表笔，确认电量 >50%，表上进入 **`设置 → 其他设置 → USB 连接`** 插电脑出现虚拟 U 盘；
2. 将下载的 `.bin` 拷入 U 盘根目录，并**确保文件名以 `dm40` 开头**（如改名为 `dm40fw.bin`），且根目录**只能有这一个 `dm40*.bin`**（保留原有的 `CONFIG.BIN` 和 `LOGO.JPG`）；
3. 安全弹出 U 盘、拔线、关机再开机，等待约 10~20 秒进度条跑完（**期间切勿断电**）；
4. **⚠️ 刷完后必做备份**：重新插 USB 打开卷标 `DM40` 的虚拟盘，立刻把 **`INFO/` 整个文件夹**（含 `CALIB.BIN`、`BOOTDATA.BIN`、`UID.BIN`）和 **`DEBUG/SPIFLASH.BIN`** 复制到你的电脑硬盘妥善保存。

### 第 2 步：配置电脑连接（USB / 蓝牙二选一，建议两个都配）

- **配置 USB 有线（Windows）**：
  1. 下载并**以管理员身份运行** [Zadig](https://zadig.akeo.ie/)；
  2. 点击 `Options` → 勾选 `List All Devices`；
  3. 下拉列表选中 **`DM40 multimeter (opendm40) (Interface 0)`**（⚠️ **严禁选 Interface 1**，那是虚拟 U 盘！）；
  4. 右侧目标驱动选 **`WinUSB`**，点击 `Install Driver` 安装完成即可。
- **配置蓝牙无线（Windows）**：
  1. 表上开启 **`设置 → 其他 → 蓝牙`**；
  2. 在 Windows 蓝牙设置中搜索并配对 **`C-1-ATK-DM40-CALI`**；
  3. 配对后系统会自动生成蓝牙串口（如 `COM15`），DM40 Studio 启动时自动识别，无需手动填写端口号。

### 第 3 步：安装 Python 依赖并启动上位机

需要 **Python 3.10+**（Windows 建议从 [python.org](https://www.python.org/downloads/) 安装，避免使用 Microsoft Store 占位命令）：

```bash
git clone https://github.com/BinDi999/DM40-Studio.git
cd DM40-Studio
pip install -r requirements.txt
```

启动方式：
- **Windows 一键启动**：双击仓库根目录下的 **`启动DM40上位机.bat`**（自动识别后台是否已在运行，避免端口冲突，自动拉起浏览器；也可右键创建快捷方式放到桌面，图标位于 `web/dm40.ico`）；
- **命令行启动（Windows / Linux / macOS）**：
  ```bash
  python dm40_studio.py
  ```
  浏览器访问 **http://127.0.0.1:8400**（可通过环境变量 `DM40_STUDIO_PORT=8401` 自定义端口）。

---

## 上位机操作与快捷键说明

| 页面 / 区域 | 操作技巧 |
| :--- | :--- |
| **顶部状态栏** | 切换 `自动 / USB / 蓝牙`、一键开关 `🔊 电脑蜂鸣`、`🔗 画面联动`，实时显示当前帧率/采样率、AI 协同次数与安全告警徽章 |
| **万用表控制台** | 鼠标悬停在橙色趋势图上查看历史任意点精确值；点击「🔔 试音」或页面任意位置即可激活浏览器蜂鸣发声权限 |
| **示波器波形画布** | **鼠标滚轮**：缩放水平时基（`s/div`）<br>**`Shift` + 鼠标滚轮**：缩放垂直档位（`V/div`）<br>**鼠标悬停**：显示十字游标（精确时间 `t` 与电压 `V`）<br>**点击最左侧 12% 区域**：直接设定触发电平 |
| **真机 LCD 遥控** | **左键单击**：等同手指点真机触摸屏<br>**按住左键拖拽**：等同手指在真机屏幕上滑动（如拖波形、滑设置页）<br>**`ESC` 键**：退出全屏投屏 |
| **SCPI 原生终端** | `Enter` 发送指令，`↑ / ↓` 方向键翻阅历史命令 |

---

## 接入 AI（Antigravity / Claude Code / Cursor）

打开上位机「**AI 协同 & SCPI**」页面，点击 **「复制 JSON」**（页面已自动填入你本机真实的 Python 和脚本路径），粘贴到对应 AI 客户端的 MCP 配置中即可：

- **Antigravity**：右上角 `...` → `MCP Servers` → `Manage MCP Servers` → `View raw config`
- **Claude Desktop / Claude Code**：`claude_desktop_config.json` 或 `~/.claude.json` 的 `mcpServers`
- **Cursor**：`Settings → MCP → Add new global MCP server`

```json
{
  "mcpServers": {
    "alientek-dm40": {
      "command": "python",
      "args": [
        "/path/to/DM40-Studio/dm40_mcp.py"
      ]
    }
  }
}
```

### 接好 AI 后可以直接这样使唤它
- **电源纹波排查**：*“把示波器设成 AC 耦合、50mV/div、1ms/div，抓一帧 4000 点高清波形并做 FFT，分析一下这块板子 3.3V 电源的峰峰值纹波和主开关频率。”*
- **上电稳定性监测**：*“切到直流电压档，连续采样 20 次（间隔 0.5 秒），告诉我电压有没有漂移或跌落。”*
- **信号源+示波器环回自检**：*“打开信号发生器输出 1kHz、3Vpp 方波，再用示波器抓一帧波形出图，检查上升沿有没有过冲和振铃。”*
- **整机功耗评估**：*“切到功率计 DC 模式，帮我读出当前负载的有功功率、电压、电流和分流器压降。”*
- **串口 / Modbus 故障定位**：*“打开示波器 UART 协议解码，自动识别波特率，把当前抓到的 Modbus 帧解码给我看。”*

### 已开放的 10 个 MCP 工具
| 工具名 | 说明 |
| :--- | :--- |
| `dm40_status` | 查询连接方式（USB/蓝牙）、型号、当前档位、显示读数、温度与安全告警 |
| `dm40_read` | 不切档位读取当前值，支持连续采样并返回 `min / max / avg / std` |
| `dm40_measure` | 切换测量模式（`VDC/VAC/VACDC/VAUTO/IDC/IAC/IACDC/RES/CONT/DIOD/CAP/FREQ/TEMP/POWER`）并读数 |
| `dm40_power_read` | 读取功率计全部 13 项参数（P / S / Q / PF / Vrms / Irms / Vdc / Idc / Freq / Wh / Burden 等） |
| `dm40_scope_configure` | 配置示波器时基、V/div、耦合、偏置、触发电平/沿/扫描/源与 `RUN/STOP/SINGLE` |
| `dm40_scope_capture` | 抓取 10-bit 原始波形、计算统计与 FFT 主频，导出暗黑高清 PNG 与 CSV |
| `dm40_generator_set` | 控制内置信号发生器（`SIN/SQU/TRI/RAMP`、频率、Vpp、偏置、占空比、开关） |
| `dm40_decode_frames` | 配置并读取 `UART / Modbus RTU / DALI` 解码帧 |
| `dm40_remote_ui` | 远程点击/滑动真机触摸屏或按下实体侧键 `MENU/RUN/AUTO/MF`（仅 USB） |
| `dm40_scpi` | 透传任意原生 SCPI 指令（详见 [opendm40 SCPI Reference](https://github.com/opendm40/opendm40/blob/main/docs/manual/scpi-reference.md)） |

---

## 命令行工具（CLI）

无论是单独测试还是写自动化产测脚本，都可以直接调用 `dm40_cli.py`（上位机开着时同样自动共享端口，零冲突）：

```bash
python dm40_cli.py status                           # 查看状态与当前读数
python dm40_cli.py read -n 10 -i 0.2                # 当前档位连续采 10 次并输出统计
python dm40_cli.py measure VDC -r 6                 # 切 6V 直流电压档测量
python dm40_cli.py measure CONT                     # 切通断蜂鸣档
python dm40_cli.py scope --mode record --points 4000 --coupling AC --vdiv 0.05
python dm40_cli.py gen --wave SQU --freq 1000 --vpp 3 --duty 50 --on
python dm40_cli.py scpi "*IDN?"                     # 发送原生 SCPI 查询
```

---

## 项目结构

```text
DM40-Studio/
├── dm40_studio.py          # 上位机后端中枢 (Starlette + Uvicorn, 端口 8400, 并发代理 + REST API)
├── dm40_driver.py          # USBTMC + Bluetooth SPP 双模核心驱动、隔行 LCD 采集与共享代理
├── dm40_mcp.py             # 标准 MCP Server (10 个 AI 工具，自动感知并共享 Studio 句柄)
├── dm40_cli.py             # 命令行测试工具
├── 启动DM40上位机.bat       # Windows 一键启动器（防重复启动 + 自动定位 Python）
├── requirements.txt        # Python 依赖清单
├── mcp_config.snippet.json # 通用 MCP 配置模板
├── web/                    # 高刷暗黑工业风前端（纯原生 HTML/CSS/Canvas，零构建依赖）
│   ├── index.html
│   ├── styles.css
│   ├── app.js
│   └── dm40.ico
├── assets/
│   └── preview.png         # README 界面预览图
├── GUIDE.md                # 深度使用手册（刷机/回退/驱动排错/HTTP API/AI 实战）
└── LICENSE                 # MIT 开源协议
```

---

## 常见问题速查（FAQ）

- **Q：通断蜂鸣档真机响了，电脑怎么没响？**  
  A：现代浏览器限制网页自动播放声音，打开网页后**随便点一下页面任意位置**（或点右侧 **「🔔 试音」**）即可解锁发声；另外请确认顶部「🔊 电脑蜂鸣」为开启状态。
- **Q：Zadig 选错装成了 `Interface 1`，U 盘不见了怎么办？**  
  A：打开 Windows「设备管理器」→ 在 `Universal Serial Bus devices` 找到 `(Interface 1)` → 右键「卸载设备」并勾选删除驱动程序 → 拔插 USB 线即自动恢复 U 盘，再重新只给 **`Interface 0`** 装 WinUSB。
- **Q：切到蓝牙模式后连不上？**  
  A：确认万用表内 `设置 → 其他 → 蓝牙` 已开启，且 Windows 蓝牙里已配对 **`C-1-ATK-DM40-CALI`**（经典蓝牙串口，非 BLE）；如果刚断开蓝牙立刻重连，稍等 1 秒让 Windows 释放 RFCOMM 链路即可。
- **Q：刷了开源固件还能刷回正点原子原厂吗？校准会丢吗？**  
  A：**随时可以无损刷回原厂，出厂校准数据不会丢失。** 详细回退步骤见 [GUIDE.md](GUIDE.md#三随时无损刷回正点原子原厂固件)。

---

## 电气安全警告

> **⚠️ 严禁不加隔离直接插 USB 测市电 / 非隔离强电！**  
> 插着 USB 线连接电脑测量时，示波器探头接地夹与电脑主板 GND 相通。若误将地夹夹到市电火线或非隔离高压节点，可能导致短路并烧毁仪器及电脑主板。  
> - 测普通低压隔离直流电路（3.3V / 5V / 12V / 24V）：注意确认共地关系即可；  
> - 测市电、开关电源初级或浮地电路：**请拔掉 USB 线，改用本上位机的「📶 蓝牙无线」模式**（或串接专业 USB 电气隔离器）。

---

## 详细手册与二次开发

- 📘 **[GUIDE.md — 完整刷机、驱动排错、HTTP API 与 AI 实战指南](GUIDE.md)**
- 🔗 上游开源固件：[opendm40/opendm40](https://github.com/opendm40/opendm40)（含完整 [SCPI 指令参考](https://github.com/opendm40/opendm40/blob/main/docs/manual/scpi-reference.md)）
- 🔗 简体中文汉化固件：[xingyan4117-sketch/OpenDM40-Chinese](https://github.com/xingyan4117-sketch/OpenDM40-Chinese)

## 开源协议

本项目基于 **[MIT License](LICENSE)** 开源。如果对你有帮助，欢迎点个 **Star ⭐** 或提交 Issue / PR！
