"""集中配置：路径常量、轮询间隔、设置键名。

所有路径集中在此，便于 UI / 存储 / 托盘层统一引用。
"""
import os
import re
import sys

# 项目根目录：开发时指向脚本所在目录；PyInstaller 打包后指向临时解包目录(sys._MEIPASS)
BASE_DIR = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))

# 用户数据目录：优先 %APPDATA%/DesktopCalendar，回退到程序同级 data/
_APPDATA = os.environ.get("APPDATA")
if _APPDATA:
    DATA_DIR = os.path.join(_APPDATA, "DesktopCalendar")
else:
    DATA_DIR = os.path.join(BASE_DIR, "data")

DB_PATH = os.path.join(DATA_DIR, "calendar.db")
LOG_PATH = os.path.join(DATA_DIR, "app.log")

# 资源目录（随程序分发）：图标、默认提示音等
RESOURCES_DIR = os.path.join(BASE_DIR, "resources")
# 默认提示音（mp3，可用“设置 → 自定义提示音”替换）
DEFAULT_SOUND = os.path.join(RESOURCES_DIR, "default_sound.mp3")

# 默认轮询间隔（秒）
POLL_INTERVAL = 30

APP_NAME = "桌面日历闹钟"
VERSION = "2.1.6"  # 2.1.6 气泡交互修正：单击固定后，鼠标移到其他日程仍会切换气泡内容并跟随（上一版固定时忽略悬停，导致点过一条后移开不再变化）；固定只表示离开日程区气泡不消失，停在空白处保留最后一条；再次单击「原固定条目」才收起，单击其他条目改为固定它。2.1.5 气泡交互：单击日程可固定显示气泡（再点同一条/点空白处/Esc 收起，点另一条直接切换；悬停仍为临时预览、移开消失；固定后悬停别处不覆盖；双击编辑前自动收起）。2.1.4 悬停气泡修复：①气泡已显示时移到另一条日程立即更换内容并跟随指针（此前 schedule 在已显示时直接 return，停在旧内容）；②气泡窗口先 withdraw 再测量定位、最后 deiconify，修复长备注时先在左上角闪现再跳到指针旁；③默认折行宽度 420→640px，长备注不再又窄又高（仍受屏高 72% 上限截断并提示）。2.1.3 悬停气泡：鼠标指向日程条目约 0.45 秒弹出半透明气泡（置顶不抢焦点），显示标题/日期时间/重复/提前提醒/状态与完整备注（含【原通知】全文），超屏自动截断并提示去编辑窗口看全文；点按/滚轮/列表刷新立即收起，行与文字间移动延迟防闪烁。2.1.2 识别信任与溯源：①识别窗口新增琥珀色准确性警示（规则推断仅供参考、双击可改）；创建前若所选含中/低置信度条目先弹确认（默认「否」），避免把默认 09:00 等推断值当既定日程；②创建事件时自动把原通知整段写入备注（前缀【原通知】，超 4000 字截断，用户补充备注保留在前），全局搜索可直接搜到原文。2.1.1 识别去噪：①同一日期在通知里出现多次时，有具体时刻的那处生效，不再为只提日期的片段补默认 09:00；②"16:20前签到完毕"等准备时间不再单独成条；③标题优先取「召开…会」，补策划会/推进会/总结会等后缀；④「日期（周几）」始终视为日期注释（不依赖与基准日是否同周）；⑤地点去掉句末标点。2.1.0 稳定性加固：①Tk 回调/主线程/子线程未捕获异常统一落盘 app.log（此前 windowed exe 静默吞掉，只表现为"点了没反应"）；②替换导入前自动导出明文快照 pre_import_backup_*.json（快照失败即取消导入），导入全程事务化，失败回滚；③导出备份默认改为明文（重装/换机可恢复），DPAPI 加密改为手动勾选并在界面/说明中标明不可跨机；④旧版本仍占用单实例时弹版本提示，不再静默退出；⑤导入成功提示显示替换前自动备份路径。2.0.18 事件对话框修复：提前提醒下拉选项显示单位「分钟」（0 分钟 / 5 分钟 / 10 分钟 / 15 分钟 / 30 分钟 / 60 分钟），保存时解析回分钟整数；编辑已有事件也按带单位文案回显。2.0.17 识别窗口宽度修复：①长说明标签创建时预设初始 wraplength（此前首次布局按未折行整行文本算，实测窗口被撑到 1665px），布局前按结果表格宽度统一收敛（默认约 620px）；②格式备注从按钮行移到按钮下方独立一行并允许折行；③粘贴框默认宽度 80→60 字符、最小宽度 total_w+80→+40，可拖大。2.0.16 界面微调：①「使用提示」按钮并入工具栏最后（四字与其他按钮同宽），新增琥珀橙 Hint.TButton 专用色；展开内容显示在工具栏正下方，按钮展开时变「收起提示」，不再单独占一行；②提示/说明里「日期 + 时间」去掉空格改为「日期+时间」，避免 Tk 在空格处过早换行把短语拆开。2.0.15 识别窗口保护：窗口已有内容时，剪贴板新通知/拖入新内容先弹窗询问是否替换（默认否=保留当前内容，避免覆盖正在编辑/已识别的草稿）；空框直接填入不打扰；界面提示与使用说明同步。2.0.14 交互修复：①主界面提示改为默认收起的「使用提示 ▸」按钮，点击展开/收起（不再常驻占三行）；②识别窗口粘贴框加垂直滚动条，并与结果区用竖直 Panedwindow 分隔、可拖动调整高度；③识别窗口打开期间剪贴板监听继续生效（新通知自动填入并重新识别，不再被拦截）；④识别窗口自身注册拖放（文字/文件拖到弹窗上即可识别），主窗口已有识别窗时拖入也复用同一窗口更新。2.0.13 新手引导与备注：①主窗口常驻提示条（复制自动识别、同内容只提示一次、隐藏托盘也生效、启动前剪贴板不触发、拖放支持格式、双击月历/右键日程、使用说明入口）；②识别窗口按钮改「选择文件」，旁注支持 .txt/.md/.csv/.log/.docx/.xlsx（不支持 PDF），文件选择过滤与读取扩到 docx/xlsx；③识别窗口内明示剪贴板单次规则与结果操作说明；④设置勾选项文案注明同内容只提示一次；⑤新增「使用说明」快速上手窗口（设置/关于内入口，覆盖创建/识别/拖放/重复/错过补发/备份/托盘/排障）。2.0.12 剪贴板监听修复：①启动时把当前剪贴板记为基线并延后首轮轮询，避免启动瞬间消耗摘要/在父窗口未就绪时弹窗（导致之后重复复制同一段永不触发）；②识别窗口在父窗口隐藏到托盘/最小化时不再设 transient（Tk 会连带 withdrawn），并临时置顶 1.2s + focus_force 把窗口顶到微信等前台窗口之上；③监听启停/命中/异常全部写入 app.log（此前静默吞异常，无法定位）。2.0.11 单实例互斥修复：ctypes.windll + GetLastError() 恒为 0 → 判不出 ERROR_ALREADY_EXISTS、可双开；改用 WinDLL(use_last_error=True) + ctypes.get_last_error() + c_void_p restype/argtypes。2.0.10 统一：ui/text_menu.py 右键菜单（粘贴框/备注/便签/搜索框）也改为自定义非阻塞 Toplevel（原 tk.Menu.tk_popup 同属模态阻塞）；全工程已无 Tk 原生 tk_popup 调用。2.0.9 致命体验问题修复：日程右键菜单改自定义非阻塞 Toplevel（原 tk.Menu.tk_popup 在 Windows 是模态阻塞原生菜单，首次启动窗口未画完时右键会卡住主线程 → 屏幕只剩菜单、全部操作失灵；fault.log 实证主线程停在 tk_popup）；点击外部/Esc/列表刷新自动关闭。2.0.8 体验修复：①编辑保存后强制重绘（渲染签名补 label_color，修复只改标签色/提前量时列表不刷新）；②识别勾选图标 20px→40px；③工具栏按钮宽度 width=-11→9（Tk 默认把按钮撑到 11 字符宽，实测 87px，现约 73px，省约 1 字宽）；2.0.7 体验细节：①标签色条 4px→8px；②日程列表加 Canvas 滚动条（条目多/窗口缩小可滚动）；③日程条目右键菜单（编辑/删除）；④关于软件移入系统设置，工具栏 11→10；⑤按钮左右内边距 (4,5)→(2,5) 更紧凑；⑥取消组间额外间距，按钮间距统一；⑦识别结果勾选图标改 20px 图标（原 ☑ 字符太小）。2.0.6 工具栏统一四字并压缩宽度：全部按钮文案改为 4 字（新建日程/编辑日程/删除日程/识别日程/全局搜索/新建便签/便签管理/隐藏日历/隐藏托盘/系统设置/关于软件），按钮内边距 (10,5)->(4,5) 收紧，组间额外留白 8px 强化分组；纯视觉版本。2.0.5 「识别日程」改用独立紫色样式 Recognize.TButton，与蓝（日程主操作）/ 绿（便签）/ 灰蓝（工具）三组区分。2.0.4 工具栏按功能类型重排：日程管理（新增/编辑/删除）→ 智能录入与查找（识别日程/搜索）→ 便签（新建便签/便签管理）→ 视图与系统（隐藏日历/最小化到托盘/设置/关于）；同组样式统一（蓝=日程主操作、灰蓝=工具与视图、绿=便签）。2.0.3 剪贴板监听 + 文档拖放：①复制通知后自动识别（主线程轮询、内容哈希去重、仅中/高置信度才提示、已有识别窗不重复弹，设置里可关）；②拖放扩展 .docx / .xlsx（zipfile + XML 抽正文，零新增依赖；PDF 需 20MB+ 依赖暂不支持）。2.0.2 拖放识别：把选中文字或 .txt/.md 文件直接拖到主窗口，自动打开识别对话框并完成识别（tkinterdnd2 / tkdnd；加载失败自动退回普通 Tk，仅失去拖放不影响启动）。微信 PC 版不支持拖出文字，群通知请用复制粘贴。2.0.1 体验修复：①Text/Entry 补 Windows 右键菜单（剪切/复制/粘贴/全选），便签右键粘贴经 on_change 主动落盘（原本只绑 <KeyRelease>，右键粘贴会漏存）；②识别对话框列宽/行高按当前字体实测自适应，系统界面字体调大或 DPI 缩放下不再截断文字，最小窗口宽度随列宽合计同步放大。2.0.0 会议通知自动识别日程：粘贴/导入 txt → 纯规则识别（core/schedule_parser，0.04ms/条、零依赖、带 evidence 与置信度、支持相对日期/中文数字/时间范围/多日程拆分/截止识别）→ 预览勾选（已存在的默认不选、时间冲突二次确认）→ 一键创建。识别绝不自动落库，必须人工确认。1.3.1 缺陷修复：①EventDialog._build 误用 show() 局部变量 ev 导致 NameError，新建/编辑闹铃点击无反应（已改 self.event，并补 UI 构造冒烟测试）；②深色主题观感不佳：默认恢复浅色，auto 不再跟随系统深色，设置里移除主题入口。1.3.0 功能与加固：①详细日志开关（DEBUG 落盘，真机排障）；②运行时系统时间回拨保护（负跳变清理未来触发态）；③错过清单「提醒我一次」补响（复用 snooze 队列并解除去重）；④统一 next_occurrence / occurrences_in_month 取值实现（防「格子高亮却不响」分叉）；⑤全局搜索（事件标题/备注/日期 + 便签正文）；⑥事件标签色（加列迁移，旧库旧备份兼容）；⑦浅色/深色双主题（auto 跟随系统，切换重启生效，配色对比度自动断言）；⑧导出备份 DPAPI 加密（零新依赖，绑定当前 Windows 用户；不引入 sqlcipher）。1.2.19 三条非阻断加固：①设置项统一 schema（config.sanitize_setting，set_setting / import_json 共用，布尔 / 数值 / 颜色 / 几何 / 未知键分类夹取，结构化脏值不再崩库）；②新建默认时间抽纯函数 suggest_new_datetime，跨零点时日期同步推进到次日（用户已选日期则保留该日期）；③merge 编号冲突按内容指纹区分「重复导入」与「内容不同」，新增 on_conflict='renumber' 与 conflict / renumbered 统计，UI 明示并可选保留双方，默认 skip 行为不变。1.2.18 QA 新手实测加固（导入/容错/体验，共 17 处）：①import_json merge 改「显式 SELECT 判重 + 跳过」，不再用 ON CONFLICT DO UPDATE 覆盖本机事件/便签，并返回 events/notes 的 added/skipped 统计供 UI 提示；②settings 的 poll_interval 夹 5..300、remind_later 夹 1..120；③空标题补「日期 时间 的提醒」不再静默丢弃；④_as_bool 幂等解析 "false"/"0"/"no"，修 enabled/pinned/hidden/monthly_last_day 误启用；⑤_row_to_event 对非法 recurrence 兜底 none；⑥AlarmEngine 构造夹取 poll_interval 1..300，新增 set_poll_interval 令设置保存即时生效；⑦_run_loop 消费层过滤已上报错过清单的键（不动 _due_now 锚点，保护 1.2.17 自愈）；⑧invalidate 触发 close_for 关闭残留提醒弹窗；⑨弹窗显示提前量、同批 2 秒内只播一次声音；⑩新建默认时间改为 now+5min 向上取整、空标题带时间、过期一次性提醒弹确认。1.2.17 重复闹钟「只有当天响」根因修复与 7 项语义统一见历史注释；旧版产物保留不删。；1.2.17【核心】修复「重复闹钟只有当天响、后期都不响」：根因=_due_now 把去重标记 last_run 单独当计算锚点(ref=last)，last_run 是多日前的发生点时，next_occurrence 永远返回紧随其后的已过期发生点、触发窗口恒在过去，重启/关机数日后永久静默失效且不自愈。修复=anchor=now-grace-1s；ref=max(last,anchor)，last 仅作去重下界。同链路统一 last_run/发生点语义共 7 项：①锚点 max(last,anchor)；②dismiss 在 _pending 缺失时不写盘(不再回退点击时刻 now)+闩锁自动解除不再 pop _pending；③snooze 记住原发生点，重弹仍以 occ 落盘(不再写通知时刻)；④touch_last_run SQL 单调保护，禁止旧值倒退；⑤start() 载入忽略未来脏 last_run；⑥新增 _fired_at 实际触发时刻，_active 闩锁自动解除与发生点解耦(提前提醒不再多挂一个提前量)；⑦静默失效补 DEBUG 日志 + import_json 校验 recurrence/advance/last_run。新增跨多天重启(daily/weekly/monthly)、dismiss 兜底、snooze occ、单调写入、未来脏值等回归用例，全量 >=101 全绿。1.2.16 稍后再提醒静默丢失+dismiss last_run 修复、1.2.15 启动卡死诊断见历史记录；旧版产物保留不删。

# 设置键名（集中管理，避免散落字符串）
KEY_SOUND_ENABLED = "sound_enabled"
KEY_CUSTOM_SOUND = "custom_sound_path"
KEY_AUTOSTART = "autostart_enabled"
KEY_REMIND_LATER = "remind_later_minutes"
KEY_POLL_INTERVAL = "poll_interval"
KEY_MINIMIZE_TO_TRAY = "minimize_to_tray"
KEY_NOTE_RESTORE = "note_restore_visible"   # 启动时是否恢复显示可见便签
KEY_NOTE_COLOR = "note_default_color"        # 新建便签默认底色
KEY_WIN_GEOMETRY = "win_geometry"            # 主窗口位置/大小记忆（"zoomed" 或 "normal:WxH+X+Y"）
# 1.3.0 新增
KEY_DEBUG_LOG = "debug_log"                  # 详细日志（DEBUG 落盘，排障用）
KEY_THEME = "theme_mode"                     # 主题：auto / light / dark
KEY_BACKUP_ENCRYPT = "backup_encrypt"        # 导出备份时用 Windows DPAPI 加密
KEY_CLIPBOARD_WATCH = "clipboard_watch"      # 复制通知后自动识别（2.0.3）

# 首次启动写入的默认设置
DEFAULT_SETTINGS = {
    KEY_SOUND_ENABLED: "1",
    KEY_CUSTOM_SOUND: "",
    KEY_AUTOSTART: "0",
    KEY_REMIND_LATER: "5",
    KEY_POLL_INTERVAL: str(POLL_INTERVAL),
    KEY_MINIMIZE_TO_TRAY: "1",
    KEY_NOTE_RESTORE: "1",
    KEY_NOTE_COLOR: "#FFF4B8",
    KEY_DEBUG_LOG: "0",
    KEY_THEME: "light",
    # 2.1.0：默认改为明文导出——DPAPI 加密绑定本机本账户，重装/换机后解不开，
    # 而导出备份最常见的动机正是迁移；需要防窥时再手动勾选加密。
    KEY_BACKUP_ENCRYPT: "0",
    KEY_CLIPBOARD_WATCH: "1",
}

# 主题可选值（auto = 跟随 Windows 应用主题）
THEME_MODES = ("auto", "light", "dark")

# 1.3.0 事件标签色（右侧列表左侧色条 + 日历格子左侧细条）
# 空串 = 无标签。取低饱和商务色，深色主题下同样可辨。
LABEL_COLORS = [
    ("", "无标签"),
    ("#C00000", "红"),
    ("#ED7D31", "橙"),
    ("#BF9000", "金"),
    ("#548235", "绿"),
    ("#2F5496", "蓝"),
    ("#7030A0", "紫"),
    ("#808080", "灰"),
]

# 提前提醒分钟可选值
ADVANCE_OPTIONS = [0, 5, 10, 15, 30, 60]
# 2.0.18：下拉显示文案带「分钟」单位（原本直接显示 0/5/10 等裸数字，用户不知道单位）
ADVANCE_LABELS = [f"{m} 分钟" for m in ADVANCE_OPTIONS]

# 便签：内置调色板（黄 / 蓝 / 绿 / 粉 / 灰）
NOTE_COLORS = ["#FFF4B8", "#D6E4FB", "#D7F0DB", "#FBD9E8", "#EDEDED"]
DEFAULT_NOTE_COLOR = "#FFF4B8"
NOTE_DEFAULT_W = 440
NOTE_DEFAULT_H = 360
NOTE_DEFAULT_X = 200
NOTE_DEFAULT_Y = 200
NOTE_NEW_OFFSET = 30   # 连续新建便签时的位置偏移，避免完全重叠

# ---------------------------------------------------------------------------
# 1.2.19 设置项统一 schema
#
# 背景：1.2.18 只在 import_json 里对 poll_interval / remind_later_minutes 两个
# 键夹取，其余设置原样写库；set_setting 则完全不校验。脏备份里若出现
# {"sound_enabled": {"a": 1}} 这类非字符串值，sqlite3 绑定参数会直接抛
# ProgrammingError，整包导入失败；布尔 / 颜色 / 几何脏值还会让 UI 读出怪值。
# 现在把「类型 + 取值范围」集中在这里，写库的两条路径（UI 保存、备份导入）
# 共用同一个 sanitize_setting；后续 1.3.x 新增设置也须在此登记。
# ---------------------------------------------------------------------------
_BOOL_SETTING_KEYS = (
    KEY_SOUND_ENABLED, KEY_AUTOSTART, KEY_MINIMIZE_TO_TRAY, KEY_NOTE_RESTORE,
    KEY_DEBUG_LOG, KEY_BACKUP_ENCRYPT, KEY_CLIPBOARD_WATCH,
)
# 枚举型设置：非法值回退默认（1.3.0 主题模式）
_ENUM_SETTING_RULES = {
    KEY_THEME: (THEME_MODES, "auto"),
}
_INT_SETTING_RULES = {
    KEY_POLL_INTERVAL: (5, 300, POLL_INTERVAL),
    KEY_REMIND_LATER: (1, 120, 5),
}
_FALSE_STRINGS = ("", "0", "false", "no", "off", "none", "null")
_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
_GEOMETRY_RE = re.compile(r"^(?:zoomed|normal:\d{2,5}x\d{2,5}[+-]\d+[+-]\d+)$")
_MAX_SETTING_LEN = 4096


def sanitize_setting(key: str, value) -> str:
    """把任意来源的设置值规范化成可安全写入 settings(TEXT) 的字符串。

    未知键原样转字符串（保留向后兼容，不阻断自定义 / 未来键）；布尔键统一
    "1"/"0"，与主程序 `== "1"` 的读取方式一致；数值键夹到合法区间；颜色 /
    窗口几何格式不符时回退默认（空串对 decoder 即「用默认值」）。
    结构化脏值（dict/list/tuple/set）一律丢弃为空串，不拼成乱字符串写库。
    """
    if isinstance(value, bool):
        text = "1" if value else "0"
    elif value is None:
        text = ""
    elif isinstance(value, (dict, list, tuple, set)):
        text = ""
    else:
        text = str(value).strip()
    if key in _BOOL_SETTING_KEYS:
        return "0" if text.strip().lower() in _FALSE_STRINGS else "1"
    if key in _INT_SETTING_RULES:
        lo, hi, default = _INT_SETTING_RULES[key]
        try:
            return str(max(lo, min(int(text), hi)))
        except (TypeError, ValueError):
            return str(default)
    if key in _ENUM_SETTING_RULES:
        allowed, default = _ENUM_SETTING_RULES[key]
        return text if text in allowed else default
    if key == KEY_NOTE_COLOR:
        return text if _COLOR_RE.match(text) else DEFAULT_NOTE_COLOR
    if key == KEY_WIN_GEOMETRY:
        return text if _GEOMETRY_RE.match(text) else ""
    return text[:_MAX_SETTING_LEN]
