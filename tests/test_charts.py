from web.admin import charts


def test_a_quiet_week_counts_zero():
    chart = charts.week_chart({"2026-11-02": {"n": 4}, "2026-11-16": {"n": 2}}, [("n", "Views")])
    assert chart["weeks"] == ["2026-11-02", "2026-11-09", "2026-11-16"]
    assert chart["series"][0]["points"] == "5,8.0 15,100.0 25,54.0"  # the top at 8, zero at the bottom
    assert chart["first"] == "02 Nov 2026" and chart["last"] == "16 Nov 2026"
    assert chart["top"] == "4" and chart["tips"][1]["text"] == "Week of 2026-11-09: Views 0"


def test_stacked_bars_share_one_scale():
    chart = charts.week_chart({"2026-11-16": {"a": 1.0, "b": 3.0}}, [("a", "Intern"), ("b", "Editor")],
                              stacked=True, money=True)
    intern, editor = chart["series"]
    assert intern["bars"] == [{"x": 2, "y": 77.0, "height": 23.0}]
    assert editor["bars"] == [{"x": 2, "y": 8.0, "height": 69.0}]  # on top of the intern's
    assert chart["top"] == "$4.00"


def test_one_week_is_a_short_line_and_no_weeks_no_chart():
    assert charts.week_chart({"2026-11-16": {"n": 1}}, [("n", "Views")])["series"][0]["points"] == "2,8.0 8,8.0"
    assert charts.week_chart({}, [("n", "Views")]) is None
