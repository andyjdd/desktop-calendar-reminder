# 系统架构设计文档：桌面日历提醒（Desktop Calendar Reminder）

> 角色：架构师「高见远」 / Bob
> 技术栈（已锁死）：Python 3.11+ · tkinter+ttk · sqlite3 · pystray · winsound · winreg · Windows 本机运行
> 语言：简体中文

---

## 1. 实现方案与框架选型

### 1.1 核心难点分析

| 难点 | 说明 |
|------|------|
| 后台持续轮询触发提醒 | tkinter 是单线程事件循环，闹钟轮询必须在独立线程，且弹窗要通过 `root.after(0, ...)` 切回主线程，否则会卡 UI 或崩溃。 |
| 重复事件"下一次到期"运行时计算 | 不落库实例，单条主事件要覆盖无限未来；规则含月末钳制（29/30/31 在小月按当月最后一天）。 |
| 置顶弹窗 + 响铃 + 稍后再提醒 | 响铃用 `winsound` 播放 wav；弹窗用 `Toplevel` 置顶；"稍后再提醒"需一个内存 snooze 队列。 |
| 系统托盘常驻 | 关闭最小化到托盘、双击恢复、右键退出；pystray 自带线程循环，需与主线程双向回调。 |
| 无显示环境可单元测试 | core 纯逻辑层必须**不 import tkinter / pystray**，以便 headless 下直接 `pytest`。 |

### 1.2 分层与解耦策略（重点）

采用**三层 + 协议接口**架构：

- **`core/`（纯逻辑层，零 tkinter/pystray 依赖）**：`models`、`storage`、`recurrence`、`alarm_engine`、`notifier`(协议)。这层可在无显示环境直接跑测试。
- **`ui/`（表现层，依赖 tkinter）**：`main_window`、`calendar_view`、`event_dialog`、`settings_dialog`、`notification_popup`。
- **`tray/`（系统托盘层）**：`tray_icon`，依赖 pystray + Pillow。
- **解耦关键**：`AlarmEngine` 不直接依赖具体 UI，而是依赖 `NotifierProtocol`（仅 `fire(event)`）。UI 的 `NotificationPopup` 实现该协议。测试时注入 `FakeNotifier` 即可验证触发逻辑。
- **数据模型共享**：UI 与逻辑共用同一个 `Event` dataclass，避免 DTO 互转。
- **仓储模式**：`Storage` 类封装全部 SQL；逻辑层只调用 `Storage` 方法，SQL 不散落各处。

### 1.3 框架选型理由

- tkinter + ttk：已锁死，标准库 GUI，足以做简洁界面。
- sqlite3：已锁死，标准库，满足"明文 + 文件权限"决策（不引 sqlcipher）。
- pystray：系统托盘唯一成熟方案；加载图标需 `PIL.Image`（即 Pillow）。
- 不引入 ORM、不引入 APScheduler/asyncio：轮询用 `threading.Thread` + `time.sleep(poll_interval)` 足够轻量。

---

## 2. 文件列表（完整目录树）

```
desktop_calendar_reminder/
├── main.py                     # 程序入口：初始化 Storage、加载设置、装配托盘/闹钟/UI、进入主循环
├── requirements.txt           # 第三方依赖（pystray, Pillow）+ 开发依赖（pytest）
├── README.md                  # 使用说明、运行与打包方式
├── config.py                  # 路径常量、轮询间隔、默认参数、设置键名集中管理
├── core/
│   ├── __init__.py
│   ├── models.py              # Event 数据模型（dataclass）、RecurrenceType 常量
│   ├── storage.py             # Storage 仓储：建表/CRUD/导出/导入/设置读写
│   ├── recurrence.py          # Recurrence：计算下一次事件时间（含月末钳制）
│   ├── alarm_engine.py        # AlarmEngine：后台轮询线程、到期检测、snooze 队列
│   └── notifier.py            # NotifierProtocol 定义（测试用 FakeNotifier 也放这里）
├── ui/
│   ├── __init__.py
│   ├── main_window.py         # MainWindow：主窗口、工具栏、装配各组件
│   ├── calendar_view.py       # MonthCalendar：月历网格、事件高亮、月份切换
│   ├── event_dialog.py        # EventDialog：新增/编辑事件表单
│   ├── settings_dialog.py     # SettingsDialog：自启/提示音/备份
│   └── notification_popup.py  # NotificationPopup：置顶 Toplevel 弹窗（实现 NotifierProtocol）
├── tray/
│   ├── __init__.py
│   └── tray_icon.py           # TrayIcon：pystray 封装（常驻/双击恢复/右键退出）
├── resources/
│   ├── default_sound.wav      # 默认提示音（wav）
│   └── icon.ico               # 窗口/托盘图标
└── tests/
    ├── __init__.py
    ├── test_storage.py
    ├── test_recurrence.py
    └── test_alarm_engine.py
```

> 共 **13 个源文件** + 文档/资源，符合 12–16 预期。

---

## 3. 数据结构与接口（类图）

### 3.1 核心类（mermaid classDiagram）

```mermaid
classDiagram
    class Event {
        +int id
        +str title
        +date date
        +time time
        +str note
        +str recurrence
        +int advance_minutes
        +bool enabled
        +datetime last_run
        +event_datetime() datetime
        +trigger_datetime() datetime
    }
    class Storage {
        +str db_path
        +init_db() None
        +add_event(e: Event) int
        +update_event(e: Event) None
        +delete_event(id: int) None
        +get_event(id: int) Event
        +get_all_events() List~Event~
        +get_events_in_range(start: date, end: date) List~Event~
        +get_setting(key: str, default: str) str
        +set_setting(key: str, value: str) None
        +export_json(path: str) None
        +import_json(path: str) None
    }
    class Recurrence {
        +next_occurrence(e: Event, after: datetime) datetime
        +next_trigger(e: Event, after: datetime) datetime
    }
    class NotifierProtocol {
        <<interface>>
        +fire(event: Event) None
    }
    class AlarmEngine {
        -Thread _thread
        -bool _running
        -dict _snooze
        +int poll_interval
        +start() None
        +stop() None
        +_run_loop() None
        +_due_now(now: datetime) List~Event~
        +snooze(event: Event) None
        +dismiss(event: Event) None
        +next_due_map() Dict~int, datetime~
    }
    class NotificationPopup {
        +fire(event: Event) None
        -_play_sound() None
        -_on_dismiss(event: Event) None
        -_on_snooze(event: Event) None
    }
    class TrayIcon {
        -Icon _icon
        -Thread _thread
        +run() None
        +stop() None
        +update_tooltip(text: str) None
    }
    class MainWindow {
        +show() None
        +hide() None
        +refresh() None
        -_on_new() None
        -_on_day_selected(d: date) None
    }
    class MonthCalendar {
        +render(month: date) None
        +highlight(dates: Set~date~) None
        +on_day_click(cb: Callable) None
        +on_day_double_click(cb: Callable) None
    }
    class EventDialog {
        +__init__(parent, event: Event|None) None
        +show() Event|None
    }
    class SettingsDialog {
        +show() None
    }

    AlarmEngine --> Storage : uses
    AlarmEngine --> Recurrence : uses
    AlarmEngine --> NotifierProtocol : notifies
    NotificationPopup ..|> NotifierProtocol : implements
    NotificationPopup --> AlarmEngine : snooze / dismiss
    MainWindow --> Storage : reads
    MainWindow --> MonthCalendar : contains
    MainWindow --> EventDialog : opens
    MainWindow --> SettingsDialog : opens
    MainWindow --> AlarmEngine : refresh
    TrayIcon ..> MainWindow : on_show / on_exit
    Storage --> Event : maps rows
```

### 3.2 sqlite 表结构

**`events`**

| 字段 | 类型 | 约束 | 说明 |
|------|------|------|------|
| id | INTEGER | PK AUTOINCREMENT | 主键 |
| title | TEXT | NOT NULL | 标题 |
| date | TEXT | NOT NULL | 事件日期 `YYYY-MM-DD` |
| time | TEXT | NOT NULL | 事件时间 `HH:MM`（24h） |
| note | TEXT | NOT NULL DEFAULT '' | 备注 |
| recurrence | TEXT | NOT NULL DEFAULT 'none' | `none` \| `daily` \| `weekly` \| `monthly` |
| advance_minutes | INTEGER | NOT NULL DEFAULT 0 | 提前提醒分钟（0/5/10/15/30/60） |
| enabled | INTEGER | NOT NULL DEFAULT 1 | 1 启用 / 0 禁用 |
| last_run | TEXT | NULL | **预留**：上次实际触发时间（ISO datetime），错过补发（REQ-018）将来扩展用 |

**`settings`（键值对）**

| 字段 | 类型 | 约束 | 说明 |
|------|------|------|------|
| key | TEXT | PK | 设置键 |
| value | TEXT | | 设置值（统一存字符串） |

**预置设置键**（首次启动写入默认值）：
- `sound_enabled` —— `1`/`0`（总开关）
- `custom_sound_path` —— 自定义 wav 路径，空 = 用默认音
- `autostart_enabled` —— `1`/`0`（注册表 Run 键）
- `remind_later_minutes` —— 默认 `5`
- `poll_interval` —— 默认 `30`（秒）

### 3.3 关键方法签名（文字版）

```python
# core/models.py
@dataclass
class Event:
    id: int | None = None
    title: str = ""
    date: datetime.date = ...
    time: datetime.time = ...
    note: str = ""
    recurrence: str = "none"          # none|daily|weekly|monthly
    advance_minutes: int = 0
    enabled: bool = True
    last_run: datetime.datetime | None = None

    def event_datetime(self) -> datetime.datetime:
        """事件本身的 datetime（本地时区，无 tzinfo）"""
    def trigger_datetime(self) -> datetime.datetime:
        """单次事件提醒触发时间 = event_datetime - advance_minutes"""

# core/recurrence.py
class Recurrence:
    @staticmethod
    def next_occurrence(e: Event, after: datetime.datetime) -> datetime.datetime | None:
        """after 之后最近的一次『事件时间』；none 类型且已过期返回 None"""
    @staticmethod
    def next_trigger(e: Event, after: datetime.datetime) -> datetime.datetime | None:
        """= next_occurrence(e, after) - advance_minutes；供闹钟判断"""

# core/storage.py
class Storage:
    def __init__(self, db_path: str): ...
    def init_db(self) -> None: ...
    def add_event(self, e: Event) -> int: ...
    def update_event(self, e: Event) -> None: ...
    def delete_event(self, event_id: int) -> None: ...
    def get_event(self, event_id: int) -> Event | None: ...
    def get_all_events(self) -> list[Event]: ...
    def get_events_in_range(self, start: date, end: date) -> list[Event]: ...
    def get_setting(self, key: str, default: str = "") -> str: ...
    def set_setting(self, key: str, value: str) -> None: ...
    def export_json(self, path: str) -> None: ...
    def import_json(self, path: str) -> None: ...

# core/alarm_engine.py
class AlarmEngine:
    def __init__(self, storage: Storage, notifier: NotifierProtocol,
                 poll_interval: int = 30): ...
    def start(self) -> None: ...
    def stop(self) -> None: ...
    def _run_loop(self) -> None: ...
    def _due_now(self, now: datetime) -> list[Event]: ...
    def snooze(self, event: Event) -> None: ...
    def dismiss(self, event: Event) -> None: ...
    def next_due_map(self) -> dict[int, datetime]: ...

# core/notifier.py
class NotifierProtocol(Protocol):
    def fire(self, event: Event) -> None: ...

# ui/notification_popup.py
class NotificationPopup(NotifierProtocol):
    def __init__(self, root: tk.Tk, engine: AlarmEngine,
                 sound_path_getter: Callable[[], str],
                 remind_later_getter: Callable[[], int]): ...
    def fire(self, event: Event) -> None: ...
```

---

## 4. 程序调用流程（时序图）

### 4.1 启动流程

```mermaid
sequenceDiagram
    participant M as main.py
    participant S as Storage
    participant T as TrayIcon
    participant A as AlarmEngine
    participant N as NotificationPopup
    participant W as MainWindow

    M->>S: init_db()
    S-->>M: 表已就绪
    M->>S: 预置/读取 settings
    M->>N: 创建 NotificationPopup(root, engine, getters)
    M->>A: start(notifier=N)
    A->>A: 启动后台轮询线程
    M->>T: run(on_show=W.show, on_exit=M.shutdown)
    M->>W: show()
    W->>S: get_events_in_range(本月起止)
    S-->>W: events
    W->>W: MonthCalendar.render + 高亮有事件的日期
```

### 4.2 一次闹钟触发流程

```mermaid
sequenceDiagram
    participant L as AlarmEngine._run_loop
    participant R as Recurrence
    participant S as Storage
    participant N as NotificationPopup
    participant U as 用户

    loop 每 poll_interval 秒
        L->>S: get_all_events()（仅 enabled）
        loop 每个事件
            L->>R: next_trigger(event, now)
            R-->>L: 下次触发时间 或 None
            alt 触发时间 <= now 且不在 snooze 队列
                L->>N: fire(event)
                N->>N: _play_sound()（winsound 播放 wav）
                N->>U: 置顶弹窗（标题 / 时间 / 备注）
                alt 用户点击「知道了」
                    U->>N: dismiss
                    N->>L: dismiss(event)
                    L->>S: update last_run（可选）
                else 用户点击「稍后再提醒」
                    U->>N: snooze
                    N->>L: snooze(event)
                    L->>L: _snooze[id] = now + remind_later_min
                end
            end
        end
    end
```

### 4.3 "下一次到期"计算时机

- **后台轮询**：每次 poll，对每个 enabled 事件调用 `Recurrence.next_trigger(event, now)` 与当前时间比较。
- **UI 展示**：MainWindow 渲染"下次提醒"列 / 日历 tooltip 时调用 `next_trigger`；可缓存 `AlarmEngine.next_due_map()` 避免重复计算。
- **事件变更**：新增/编辑/删除后，UI 刷新日历高亮；闹钟下一次 poll 自然覆盖；也可主动触发一次扫描。
- **重复事件不落库实例**：仅靠 `next_occurrence` 递增计算，单条主事件即可覆盖无限未来。

---

## 5. 任务列表（有序，含依赖）

| ID | 任务名 | 源文件 | 依赖 | 优先级 |
|----|--------|--------|------|--------|
| T1 | 项目骨架与依赖 | `main.py`(入口骨架)、`requirements.txt`、`config.py`、`README.md`(骨架)、`desktop_calendar_reminder/` 目录与 `__init__.py` | — | P0 |
| T2 | 数据模型 + 存储层 | `core/models.py`、`core/storage.py`、`core/__init__.py` | T1 | P0 |
| T3 | 重复规则计算 | `core/recurrence.py` | T2 | P1 |
| T4 | 闹钟引擎（含协议） | `core/alarm_engine.py`、`core/notifier.py`(NotifierProtocol + FakeNotifier) | T2, T3 | P0 |
| T5 | 通知弹窗（UI） | `ui/notification_popup.py`、`resources/default_sound.wav` | T4 | P0 |
| T6 | 系统托盘 | `tray/tray_icon.py`、`resources/icon.ico` | T1 | P0 |
| T7 | 主窗口 + 月历视图 | `ui/main_window.py`、`ui/calendar_view.py`、`ui/__init__.py` | T2, T5, T6 | P0 |
| T8 | 新增/编辑事件对话框 | `ui/event_dialog.py` | T2, T7 | P0 |
| T9 | 设置对话框（自启/提示音/备份） | `ui/settings_dialog.py` | T2, T7 | P1 |
| T10 | 打包说明与 README | `README.md`(完整定版)、`requirements.txt`(定版) | T1–T9 | P2 |
| T11 | 单元测试 | `tests/test_storage.py`、`tests/test_recurrence.py`、`tests/test_alarm_engine.py`、`tests/__init__.py` | T2, T3, T4 | P1 |

**依赖链说明**：T1 为所有任务基础；T2 依赖 T1；T3 依赖 T2；T4 依赖 T2+T3；T5 依赖 T4；T6 依赖 T1；T7 依赖 T2/T5/T6；T8/T9 依赖 T7；T10 依赖全部；T11 依赖 T2/T3/T4（可在 T4 后尽早并行开展，不必等 UI）。

---

## 6. 依赖包列表

**第三方（运行时）**
- `pystray>=0.19.0` —— 系统托盘常驻（双击恢复/右键退出）。注意：pystray 加载图标需 `PIL.Image`。
- `Pillow>=10.0.0` —— 为 pystray 提供 `Image`；亦可用于窗口图标缩放。

**标准库已覆盖（无需安装）**
- `tkinter` / `tkinter.ttk` —— GUI
- `sqlite3` —— 本地存储
- `winsound` —— 播放 wav 提示音
- `winreg` —— 写注册表 Run 键实现开机自启
- `datetime` / `logging` / `threading` / `os` / `json` —— 日期、日志、线程、路径、备份导入导出

**开发/测试依赖**
- `pytest>=7.0` —— 仅测试环境；core 层无 tkinter 依赖，可直接 headless 运行。

> 说明：刻意不引入 ORM（SQLAlchemy）、不引入 sqlcipher、不引入调度框架（APScheduler），以保持轻量并满足"明文 sqlite + 文件权限"决策。

---

## 7. 共享知识（跨文件约定）

- **日期/时间格式**
  - 外部（UI 输入、DB 存储、JSON 备份）一律 ISO 字符串：`date` = `YYYY-MM-DD`，`time` = `HH:MM`（24 小时）。
  - 内部计算统一用 `datetime.datetime`（**不带 tzinfo，仅本地时区**，遵循"仅本地时区"决策，不做任何时区转换）。
  - `last_run` 存 ISO `YYYY-MM-DD HH:MM:SS`。
- **路径策略**（`config.py` 集中暴露）
  - `BASE_DIR` = `main.py` 所在目录
  - `RESOURCES_DIR` = `BASE_DIR/resources`
  - `DATA_DIR` = `os.path.expandvars('%APPDATA%/DesktopCalendar')`（不存在则 `os.makedirs`，回退到 `BASE_DIR/data`）
  - `DB_PATH` = `DATA_DIR/calendar.db`
  - `LOG_PATH` = `DATA_DIR/app.log`
  - `DEFAULT_SOUND` = `RESOURCES_DIR/default_sound.wav`
  - 资源（图标/默认音）随程序分发放 `resources/`；用户数据（DB/日志/自定义音路径记录）放 `APPDATA`，避免升级被覆盖。
- **模块调用约定**
  - `core/` 层**禁止 import tkinter / pystray**；`ui/`、`tray/` 可 import `core/`。
  - `AlarmEngine` 只依赖 `NotifierProtocol`，不直接构造 UI；由 `main.py` 在启动时把 `NotificationPopup` 注入。
  - 跨层数据传递一律用 `Event` dataclass，不传裸 dict。
  - 所有 SQL 写操作统一经过 `Storage`，禁止散落。
- **设置读写**：一律走 `Storage.get_setting/set_setting`，键名集中在 `config.py` 常量（如 `KEY_SOUND_ENABLED`）。
- **日志策略**：`logging.basicConfig(filename=LOG_PATH, level=INFO, format='%(asctime)s %(levelname)s %(name)s %(message)s')`；核心层用 `logging.getLogger(__name__)`。UI 异常也记日志，避免静默失败；后台线程异常需 try/except 并 log。
- **线程安全**：AlarmEngine 独立线程轮询；与 UI 交互（弹窗）通过 `root.after(0, ...)` 切回主线程；Storage 操作为短事务，必要时加 `threading.Lock`。
- **提醒触发语义**：`trigger_time = next_occurrence(event, now) - advance_minutes`；`trigger_time <= now` 即视为到期。

---

## 8. 待明确事项（需主理人拍板）

> 以下均为尚未锁定的细节，未与已决策项重复。

1. **默认轮询间隔**：建议 30 秒（`poll_interval=30`）。是否可接受？更短（如 10s）更准时但略费 CPU。
2. **"稍后再提醒"是否跨重启保留**：首版建议仅内存（重启后按原触发逻辑重新评估）。是否同意不持久化 snooze？
3. **数据备份格式**：建议导出为人类可读 **JSON**（含 events + settings），导入时做字段校验；冲突按 id 覆盖。是否采用 JSON 而非 SQL dump？
4. **图标与默认提示音素材**：`resources/icon.ico` 与 `resources/default_sound.wav` 由谁提供？是否由我先用占位资源生成、后续替换？
5. **编辑已存在重复事件**：重复类型/时间变更后，历史的"已触发"状态是否需重置（清空 last_run）？建议变更即重置。
6. **导入时自定义提示音路径失效**：导入到另一台机器 wav 路径可能不存在，建议回退默认音（与设置对话框逻辑一致），是否认可？
