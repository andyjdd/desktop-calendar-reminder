"""会议通知识别回归：15 条真实场景样本（1.3.1 之后的 V2.0 内核）。

样本取自施工企业常见通知格式（微信群消息、OA 通知、邮件正文）。
每条都断言「日期 / 时间 / 置信度 / 关键字段」——识别准确率必须可量化，
不能只靠"看起来能用"。
"""
import datetime
import unittest

from core.schedule_parser import recognize, dedupe

BASE = datetime.date(2026, 12, 14)  # 周一


def one(text: str):
    got = recognize(text, base=BASE)
    if not got:
        raise AssertionError(f"未识别出任何日程: {text!r}")
    return got[0]


class StandardNoticeTest(unittest.TestCase):
    def test_ymd_pm_with_weekday_note(self):
        p = one("定于2026年12月15日（星期一）下午2:30在三楼会议室召开安全生产例会，请各部门负责人准时参加。")
        self.assertEqual(p.date, datetime.date(2026, 12, 15))
        self.assertEqual(p.time, datetime.time(14, 30))
        self.assertEqual(p.confidence, "high")
        self.assertIn("例会", p.title)
        self.assertIn("三楼会议室", p.location)

    def test_about_notice_multiline(self):
        p = one("关于召开山东交通学院项目技术交底会的通知\n时间：2026年12月16日上午9:00\n地点：项目部会议室")
        self.assertEqual(p.date, datetime.date(2026, 12, 16))
        self.assertEqual(p.time, datetime.time(9, 0))
        self.assertIn("交底会", p.title)
        self.assertIn("项目部会议室", p.location)

    def test_relative_tomorrow(self):
        p = one("明天下午3点在二楼会议室开标前评审，请商务、技术负责人参加。")
        self.assertEqual(p.date, datetime.date(2026, 12, 15))
        self.assertEqual(p.time, datetime.time(15, 0))
        self.assertEqual(p.confidence, "medium")

    def test_this_week_friday(self):
        p = one("各位同事：本周五上午10:00公司月度经营分析会，地点：总部第一会议室。")
        self.assertEqual(p.date, datetime.date(2026, 12, 18))
        self.assertEqual(p.time, datetime.time(10, 0))
        self.assertIn("分析会", p.title)

    def test_time_range_duration(self):
        p = one("12月20日9:00-11:30 进行质量体系外审首次会议")
        self.assertEqual(p.date, datetime.date(2026, 12, 20))
        self.assertEqual(p.time, datetime.time(9, 0))
        self.assertEqual(p.duration_minutes, 150)
        self.assertIn("会议", p.title)

    def test_cn_range_pm(self):
        p = one("12月15日下午2点至4点，集团领导来项目检查")
        self.assertEqual(p.time, datetime.time(14, 0))
        self.assertEqual(p.duration_minutes, 120)

    def test_deadline_is_flagged(self):
        p = one("请于12月18日前报送本月进度报表")
        self.assertEqual(p.date, datetime.date(2026, 12, 18))
        self.assertTrue(p.is_deadline)
        self.assertIn("截止", p.title)

    def test_next_monday(self):
        p = one("下周一上午9点半，监理例会，地点工地会议室")
        self.assertEqual(p.date, datetime.date(2026, 12, 21))
        self.assertEqual(p.time, datetime.time(9, 30))

    def test_dash_date(self):
        p = one("2026-12-22 14:00 消防演练")
        self.assertEqual(p.date, datetime.date(2026, 12, 22))
        self.assertEqual(p.time, datetime.time(14, 0))

    def test_chinese_numerals(self):
        p = one("兹定于十二月二十五日下午两点整在多功能厅召开年度总结大会")
        self.assertEqual(p.date, datetime.date(2026, 12, 25))
        self.assertEqual(p.time, datetime.time(14, 0))
        self.assertIn("总结大会", p.title)
        self.assertIn("多功能厅", p.location)

    def test_evening_no_date_low_confidence(self):
        got = recognize("晚上7点项目调度视频会", base=BASE)
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0].date, BASE)
        self.assertEqual(got[0].time, datetime.time(19, 0))
        self.assertEqual(got[0].confidence, "low")

    def test_notice_prefix_and_training(self):
        p = one("【通知】12月17日（周四）上午8:30 安全教育培训")
        self.assertEqual(p.date, datetime.date(2026, 12, 17))
        self.assertEqual(p.time, datetime.time(8, 30))
        self.assertIn("培训", p.title)

    def test_explicit_labelled_fields(self):
        p = one("会议时间：12月19日 15:00；会议地点：五楼小会议室")
        self.assertEqual(p.date, datetime.date(2026, 12, 19))
        self.assertEqual(p.time, datetime.time(15, 0))
        self.assertIn("五楼小会议室", p.location)


class EdgeCaseTest(unittest.TestCase):
    def test_empty_returns_nothing(self):
        self.assertEqual(recognize(""), [])
        self.assertEqual(recognize("   \n  "), [])

    def test_pure_text_returns_nothing(self):
        self.assertEqual(recognize("今天天气不错，大家辛苦了。", base=BASE), [])

    def test_multiple_times_split_into_multiple(self):
        got = recognize("12月15日上午9点开会，下午2点检查", base=BASE)
        self.assertEqual(len(got), 2)
        self.assertEqual([p.time.strftime("%H:%M") for p in got], ["09:00", "14:00"])

    def test_multiple_dates_split(self):
        got = recognize("12月15日上午9点开会；12月16日下午2点检查", base=BASE)
        self.assertEqual(len(got), 2)
        self.assertEqual([p.date.day for p in got], [15, 16])

    def test_dedupe_same_fingerprint(self):
        text = "12月15日上午9点召开安全生产例会"
        got = recognize(text, base=BASE)
        self.assertEqual(len(dedupe(got + got)), len(got))

    def test_sorted_by_time(self):
        got = recognize("12月15日下午2点检查，上午9点开会", base=BASE)
        self.assertEqual([p.time.hour for p in got], [9, 14])

    def test_repeated_date_and_checkin_time_collapse_to_main_event(self):
        # 2.1.1：同一通知里重复提到同一日期 + 16:20 前签到，不应生成 3 条
        text = (
            "会议通知:\n"
            "根据分公司工作安排，12月22日下午召开中集二期项目策划会。\n"
            "一、会议时间\n"
            "12月22日（周二）下午16:30正式开始，16:20前签到完毕。\n"
            "二、参会地点及参会人员\n"
            "1、会议地点：分公司一楼会议室。\n"
        )
        got = recognize(text, base=BASE)
        self.assertEqual(len(got), 1, [(str(p.date), str(p.time), p.title) for p in got])
        p = got[0]
        self.assertEqual(p.date, datetime.date(2026, 12, 22))
        self.assertEqual(p.time, datetime.time(16, 30))
        self.assertEqual(p.title, "中集二期项目策划会")
        self.assertEqual(p.location, "分公司一楼会议室")

    def test_weekday_note_never_creates_extra_date(self):
        # 基准日 12-14（周一），通知写 12-22（周二）：括号里的周二仍是注释，不是第二个日期
        got = recognize("12月22日（周二）下午16:30正式开会", base=BASE)
        self.assertEqual(
            [(p.date.day, p.time.hour, p.time.minute) for p in got], [(22, 16, 30)]
        )

    def test_prep_time_ignored_when_main_time_exists(self):
        got = recognize("12月22日下午16:30正式开始，16:20前签到完毕", base=BASE)
        self.assertEqual([p.time.strftime("%H:%M") for p in got], ["16:30"])

    def test_prep_time_kept_when_it_is_the_only_time(self):
        got = recognize("12月22日下午16:20前签到", base=BASE)
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0].time.strftime("%H:%M"), "16:20")


if __name__ == "__main__":
    unittest.main()
