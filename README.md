# C8051F500 CAN 固件升级工具

用 Intel HEX 通过 CAN 给 Silicon Labs C8051F500（以及同一引导程序的 C8051F50x）做主机侧升级。界面是 PyQt6，中文。没有适配器时可以用仿真把解析、擦除、写入、页 CRC、签名和复位完整走一遍。

默认协议对齐官方 AN534SW 软件包中的 `Target_BL_FW` / `Master_BL_FW`（命令码 0x90–0x98，三个 CAN ID：0x0B1 / 0x1B1 / 0x2B1），不是后来模块化笔记附录 A 的 0x10/0x20 命令集。可改参数仍放在界面和 JSON 配置里。

English summary: a PyQt6 host flasher for the official Silicon Labs AN534SW C8051F500 CAN bootloader (`Target_BL_FW`). It parses Intel HEX and speaks the Master_BL_FW command set over three standard CAN IDs at 1 Mbps. It can drive SocketCAN, SLCAN, python-can, or a ZLG ControlCAN library you install yourself. Run `python -m c8051f500_flasher`.

## 安装

需要 Python 3.10 或更新版本。

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
pip install -e .
python -m c8051f500_flasher
```

不安装成包也可以：

```bash
pip install -r requirements.txt
PYTHONPATH=src python -m c8051f500_flasher
```

依赖只有三样：PyQt6、python-can、pyserial。周立功的 `ControlCAN.dll` / `libcontrolcan.so`、PEAK 的 PCAN 驱动、candleLight 的 `pyusb` 都不随本仓库发布。缺了它们，仿真和其他后端照常可用。

跑测试：

```bash
pip install -r requirements-dev.txt
PYTHONPATH=src python -m pytest
```

界面那一项测试会拉起 PyQt。没有显示器时它使用 `QT_QPA_PLATFORM=offscreen`（测试里已经这样设置）。Linux 上若提示缺少 `libEGL.so.1`，安装 `libegl1`。

## 界面里怎么做一次升级

1. 后端选 **仿真（无需硬件）**，点 **加载示例**，再点 **连接**，然后 **开始升级**。日志里应出现 `TX`/`RX`，最后是“升级完成”。这一步不需要适配器。
2. 换成真实后端，填通道、波特率、三个 CAN ID。官方包的默认值已经填好：1 Mbps、标准帧、主机命令 `0x0B1`、写数据 `0x1B1`、设备应答 `0x2B1`。不要把 `0x1B1` 填到应答栏。
3. 点 **连接**。失败时对话框会写明缺的是驱动、库，还是接口名。
4. **选择 HEX…**。窗口会显示地址范围、数据字节数、记录条数、累加和，以及将要编程的页。落在引导区或锁字节页里的字节会被拒绝，不会发出去。
5. 先点 **读取引导信息**。确认引导类型是 `0x02`（CAN），页大小是 512，设备报告的应用区是 `0x0400`–`0xF9FF`。
6. 再点 **开始升级**。可以随时 **取消**；取消发生在当前这一帧收完之后。
7. **保存配置** 把协议字节、超时、ID 写到 JSON。下次在程序所在目录放 `c8051f500_flasher_config.json` 会自动加载。仓库里的 `src/c8051f500_flasher/resources/default_config.json` 是出厂默认值。

示例 HEX 在 `examples/sample_app.hex`，也打进了安装包。它在 `0x0600` 放了一小段数据，在 `0x0800` 放了第二页，在 `0xF9F4` 放了应用信息，4 字节签名在 `0xF9FC`–`0xF9FF`（`1B A5 C2 3D`）。

## 选择 CAN 适配器

| 后端 | 什么时候用 | 通道怎么填 | 还要准备什么 |
| --- | --- | --- | --- |
| 仿真 | 没有板子，或先确认 HEX | 忽略 | 无 |
| SocketCAN | Linux 上的 `can0`，包括已经用 `slcand` 挂上的串口 CAN | `can0` | 自己把接口拉起来，见下方命令。本程序不改波特率 |
| SLCAN | 说 Lawicel 文本协议的 USB-CAN（部分 candleLight 固件也走这条） | `/dev/ttyUSB0` 或 `COM3` | `pyserial`。CAN 波特率用 `S` 命令设置；串口波特率默认 115200 |
| python-can → `pcan` | PEAK PCAN-USB | `PCAN_USBBUS1` | PEAK 驱动。Linux 上也要装 PCAN 驱动，光有 python-can 不够 |
| python-can → `gs_usb` | candleLight / CANable 一类 gs_usb 固件 | `0` | `pip install pyusb`，以及 USB 权限 |
| python-can → `canalystii` | 创芯 / 周立功 CANalyst-II | `0` | `pip install canalystii`，并把 ControlCAN 库放到加载路径。python-can 写明时钟是 8 MHz |
| python-can → `socketcan` / `slcan` / `virtual` | 和上面同名的另一条实现，或联调 | 随接口 | 额外构造参数写在“额外参数”，例如 `device=0` |
| 周立功 ControlCAN | **USBCAN-E-U**（类型号 20）、USBCAN-2E-U、USBCAN-I/II、CANalyst-II | 设备号一般填 `0`；E-U 是单路，通道填 `0` | 先装官方 USB 驱动，再把 `ControlCAN.dll`（Windows）或 `libcontrolcan.so`（Linux）放到程序目录，或设环境变量 `CONTROLCAN_PATH`。不要把库提交进仓库 |

SocketCAN 示例（波特率必须和引导程序一致；AN534 例程是 1 Mbps）：

```bash
sudo ip link set can0 down
sudo ip link set can0 up type can bitrate 1000000
sudo ip link set can0 up
```

**USBCAN-E-U / USBCAN-2E-U** 不要填 Timing0、Timing1。按周立功《CAN 测试软件与接口函数使用手册》，必须在 `VCI_InitCAN` 之前用 `VCI_SetReference`（RefType=0）写入波特率寄存器。本工具会按你在界面里选的 CAN 波特率自动填写，1 Mbps 对应 `0x060003`（这是 36 MHz CAN 时钟下的官方值，不是 8 MHz SJA1000 时序）。

经典 USBCAN-I/II 和 CANalyst-II 仍按 **8 MHz** SJA1000 时钟填写 Timing0/Timing1，这和 python-can 的 canalystii 后端一致：

| CAN 波特率 | Timing0 | Timing1 |
| --- | --- | --- |
| 1 Mbps | 0x00 | 0x14 |
| 800 kbps | 0x00 | 0x16 |
| 500 kbps | 0x00 | 0x1C |
| 250 kbps | 0x01 | 0x1C |
| 125 kbps | 0x03 | 0x1C |
| 100 kbps | 0x04 | 0x1C |
| 50 kbps | 0x09 | 0x1C |

只有 USBCAN-I/II、CANalyst-II 才用这张表。若这类适配器是 16 MHz，表是错的，请在界面里手填 Timing0 和 Timing1，两个都要填。

较新的 USBCANFD 使用 `zlgcan.dll` 和另一套 `ZCAN_*` 接口。这个程序没有封装那套 API。USBCANFD 请用厂商自己的库，或等它在系统里变成 SocketCAN 设备后再选 SocketCAN。

## 协议从哪来

本程序默认对齐官方 AN534SW 软件包里的主机和目标源码，而不是后来模块化笔记附录 A 印出的那套命令码。对照过的文件包括：

- `Master_BL_FW/F50x_CAN.c`、`F50x_Main.c`、`F50x_Master_Interface.h`、`F50x_CRC.c`
- `Target_BL_FW/F50x_CAN.c`、`F50x_Main.c`、`F50x_Main.h`、`F50x_Master_Interface.h`、`F50x_Target_BL_InfoBlock.c`、`F50x_CRC.c`

官方主机原来是另一颗 C8051F500：电脑用 UART 把 HEX 交给那颗主机，主机再在 CAN 上对目标发命令。本程序把那颗主机的角色放到电脑上，按同一套 CAN 帧直接发给已经烧进芯片的 `Target_BL_FW`。不要改官方引导程序。

公开的 [AN533](https://www.silabs.com/documents/public/application-notes/AN533.pdf) / [AN534](https://www.silabs.com/documents/public/application-notes/AN534.pdf) PDF 描述的是稍后的模块化框架（进入命令 `0x10`、应答在 `0x1B1` 等）。如果你烧的是那一套，才需要改界面里的命令码和 ID。本工具的出厂默认值面向你已经在用的官方 `Target_BL_FW`。

### 命令与 8 字节布局

每条命令补齐到 8 字节，未用字节按填充字节（默认 `0x00`）发送。目标把这些字节标成 don't care。

| 命令 | 码 | ID | 数据字节 |
| --- | --- | --- | --- |
| `TGT_Enter_BL_Mode` | `0x90` | `0x0B1` | `[0]=0x90, [1]=CAN_DEVICE_ADDR`（默认 `0x01`） |
| `TGT_Get_Info` | `0x91` | `0x0B1` | `[0]=0x91`。连续发 3 次，每次收一包 |
| `TGT_Set_Flash_Keys` | `0x92` | `0x0B1` | `[0]=0x92, [1]=key0, [2]=key1`（先 `A5 F1`，结束时清 `00 00`） |
| `TGT_Set_Addr` | `0x93` | `0x0B1` | `[0]=0x93, [1]=bank（0）, [2..4]=地址小端 24 位` |
| `TGT_Erase_Page` | `0x94` | `0x0B1` | `[0]=0x94`，擦的是刚才 `Set_Addr` 的那一页 |
| `TGT_Write_Flash` | 无命令字节 | `0x1B1` | 8 个原始 Flash 字节。目标从当前页地址起自动递增 |
| `TGT_Get_Page_CRC` | `0x96` | `0x0B1` | `[0]=0x96`，校验刚才那一页 |
| `TGT_Write_Signature` | `0x97` | `0x0B1` | `[0]=0x97, [1..4]=SIG_BYTE0..3`（`3D C2 A5 1B`） |
| `TGT_SW_Reset` | `0x98` | `0x0B1` | `[0]=0x98`。官方主机不等待应答 |

头文件里还有 `TGT_CMD_WRITE_FLASH = 0x95`，但官方主机从不在 `0x0B1` 上发它。目标在 `0x1B1` 上收到 8 字节数据后，把内部命令码设成 `0x95` 再写 Flash。

应答一律在 `0x2B1` 上，第 0 字节是应答码：

| 码 | 含义 |
| --- | --- |
| `0x60` | `TGT_RSP_OK` |
| `0x61` | `TGT_RSP_ERROR` |
| `0x62` | `TGT_RSP_BL_MODE` |
| `0x63` | `TGT_RSP_APP_MODE` |

`TGT_Get_Info` 的应答是 8 字节：`[0]=0x60, [1]=包号, [2..7]=6 字节信息`。官方主机会连发 3 次，期望包号 0、1、2，拼成 18 字节信息块（16 字节引导信息 + 2 字节应用版本）。目标里的包号是静态变量，大于 3 才回绕，所以本程序在收包时会先对齐到包号 0。

页 CRC 应答：`[0]=0x60, [1]=CRC 低字节, [2]=CRC 高字节`。算法来自官方 `F50x_CRC.c`：初值 `0x0000`，反射多项式 `0x8408`，也就是 CRC-16/KERMIT。`"123456789"` 的校验值是 `0x2189`。

### CAN 帧

| 项目 | 值 |
| --- | --- |
| 位速率 | 1 Mbps（`CAN0BT = 0x1402`，24 MHz CAN 时钟） |
| 报文长度 | 8 字节，标准 11 位帧 |
| 主机命令 | `0x0B1`（`MSG_ID_TX_BL_CMD`） |
| 写数据 | `0x1B1`（`MSG_ID_TX_BL_WRITE8`，只用于 8 字节编程数据） |
| 设备应答 | `0x2B1`（`MSG_ID_RX_BL_RSP`） |

### 升级顺序

和官方 `Master_BL_FW/F50x_Main.c` 相同：

1. 发一次 `TGT_Enter_BL_Mode`。这次应答可以没有，应用可能随后复位进引导。
2. 等待复位（默认 0.4 s）。
3. 再发一次进入引导，必须等到 `TGT_RSP_BL_MODE`（`0x62`）。目标只在命令第 2 字节等于 `CAN_DEVICE_ADDR` 后才处理后续命令。
4. `TGT_Get_Info`（3 包）。
5. `TGT_Set_Flash_Keys(0xA5, 0xF1)`。
6. 把地址设到最后一页（默认 `0xF800`）并擦除，先清掉旧签名。
7. 对 HEX 里出现过的每一页：`Set_Addr`、擦除、按 8 字节写到 `0x1B1`、`Get_Page_CRC`。页内缺的字节按 `0xFF` 参与 CRC。
8. `TGT_Write_Signature` 写入 4 个签名字节。
9. 把密钥清成 `0x00 0x00`。
10. `TGT_SW_Reset`，不等待应答。引导程序查签名，通过就跳到应用。

CRC 不一致或中途出错时，**不会写签名，也不会发复位**。签名页已经擦掉，复位或掉电之后器件应留在引导程序里，可以再烧一次。

写缓冲默认 8 字节，与官方 `TGT_BL_BUFFER_SIZE_CODE 0x08` 一致。

### 进入引导的两种办法

- 应用固件识别 `TGT_Enter_BL_Mode`（`0x90`）后自己复位进引导。
- 复位时把强制引脚拉到有效电平。官方例程是 **P1.4**。

## 内存映射（官方 Target_BL_FW，C8051F500 64 KB）

- 应用从 **0x0400** 开始（`APP_START_ADDR`），不是模块化笔记里的 `0x0600`。
- 最后一页结束于 **0xF9FF**（`APP_LAST_PAGE_END_ADDR = 63*1024 - 2*512 - 1`）。
- 4 字节签名在 **0xF9FF、0xF9FE、0xF9FD、0xF9FC**（`SIG_BYTE0` 到 `SIG_BYTE3`）。
- 7 字节应用信息块紧挨在签名前面（`0xF9F5`–`0xF9FB`）。
- 64 KB 器件锁字节在 `0xFBFF`，含锁字节的页 `0xFA00`–`0xFBFF` 默认禁止写入。保留区 `0xFC00`–`0xFFFF`。
- 页大小 512 字节。官方页大小代码 `0x01` 表示 512，不是 2ⁿ 编码。

```
0x0000  复位向量和中断跳转        引导程序（不可由本工具擦除）
0x03FF
0x0400  应用复位向量              默认可编程区
        ……
0xF9F5  应用信息块
0xF9FC  签名字节 3（0x1B）
0xF9FD  签名字节 2（0xA5）
0xF9FE  签名字节 1（0xC2）
0xF9FF  签名字节 0（0x3D）        应用区结束
0xFA00  锁字节页                  默认禁止
0xFBFF  锁字节
0xFC00  保留
0xFFFF
```

页 CRC 算的是擦除并写完、但还没写签名时的整页。签名位置在校验时仍是 `0xFF`。HEX 里如果带了签名字节，会从页数据里拿掉，最后用界面上的 4 个签名字节写。

## 仿真在做什么

仿真后端在进程里实现了上面的官方命令状态机，用来演示界面和 HEX，**不是** CAN 控制器的时序模型，也不会模拟 P1.4。`TGT_Get_Info` 按当前配置生成官方 18 字节信息块。

## 必须在台架上确认

1. 芯片里烧的是官方 `F50x_CAN_Target_BL_FW.hex`，而不是附录 A 那套模块化引导程序。
2. 波特率是否仍是 1 Mbps。应用固件如果跑 500k，升级时仍要跟引导程序走。
3. 三个 ID 是否仍是 `0x0B1` / `0x1B1` / `0x2B1`，标准帧。
4. `CAN_DEVICE_ADDR` 是否仍是 `0x01`。
5. 应用窗口是否仍是 `0x0400`–`0xF9FF`。
6. 进入引导是应用响应 `0x90`，还是必须按住 P1.4 复位。
7. 64 位 Python 请优先使用驱动目录里的 `USBCAN_E_64.DLL`，不要用 32 位的 `ControlCAN.dll`。
8. 若不是 USBCAN-E-U，而是经典 USBCAN-I/II，再确认时钟是 8 MHz 还是 16 MHz（只影响 Timing0/1）。

## 工程布局

```
src/c8051f500_flasher/
  hexfile.py            Intel HEX
  image.py              按页组镜像，避开引导区和锁字节页
  crc16.py              可配置的 CRC-16（默认 KERMIT）
  protocol.py           官方 Master_BL_FW 命令和三个 CAN ID
  config.py             全部可改参数
  backends/             仿真、SocketCAN、SLCAN、python-can、周立功
  ui/                   PyQt6 界面
examples/sample_app.hex
tests/
```

## English

Install with `pip install -r requirements.txt` and start with `python -m c8051f500_flasher`. The default backend is a simulated official Target_BL_FW, so the HEX parser and the full erase/write/CRC/signature/reset sequence run with no adapter.

The default command set is the official AN534SW package (`0x90` enter, `0x91` info, `0x92` flash keys, `0x93` set address, `0x94` erase, 8-byte write data on ID `0x1B1`, `0x96` page CRC, `0x97` signature, `0x98` reset). Responses are `0x60`–`0x63` on ID `0x2B1`. Command frames use `0x0B1`. Flash keys are `0xA5`, `0xF1`. The default application window is `0x0400`–`0xF9FF`. Signature bytes are `0x3D 0xC2 0xA5 0x1B` at `0xF9FF` down to `0xF9FC`. Page size is 512 bytes. CRC-16/KERMIT (init 0, reflected poly `0x8408`) matches official `F50x_CRC.c`. USBCAN-E-U uses VCI_SetReference baud registers (1 Mbps = 0x060003). On 64-bit Python, the loader prefers `C:\Windows\System32\USBCAN_E_64.DLL`. The ControlCAN library is not included.
