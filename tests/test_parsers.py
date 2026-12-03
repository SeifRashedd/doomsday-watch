import json, sys, os
from datetime import date
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import doomsday_watch as w

VOX_HTML = """
<nav class="date-filter"><div class="scroll"><div class="viewport"><ol>
<li><span>Wed 16 Dec</span></li>
<li><a href="/movies/avengers-doomsday?d=20261217#showtimes">Thu 17 Dec</a></li>
<li><a href="/movies/avengers-doomsday?d=20261218#showtimes">Fri 18 Dec</a></li>
</ol></div></div></nav>
<div class="dates">
<h3 class="highlight">City Centre Alexandria</h3>
<ol class="showtimes"><li><strong>Standard</strong><ol>
<li data-id="1"><a class="action showtime" href="https://egy.voxcinemas.com/booking/0032-1">7:00pm </a></li>
</ol></li></ol>
<h3 class="highlight">City Centre Almaza</h3>
<ol class="showtimes"> <li> <strong>GOLD</strong> <ol><li data-id="0047-276882"> <span class="action showtime unavailable">11:15am</span>
</li><li data-id="0047-276887"> <span class="action showtime unavailable">7:15pm</span>
</li></ol> </li>
<li> <strong>Standard</strong> <ol><li data-id="0047-280558"> <a class="action showtime" href="https://egy.voxcinemas.com/booking/0047-280558" data-id="0047-280558">10:00am </a>
</li><li data-id="0047-280551"> <a class="action showtime" href="https://egy.voxcinemas.com/booking/0047-280551" data-id="0047-280551">7:00pm </a>
</li><li data-id="0047-276868"> <span class="action showtime unavailable">7:15pm</span>
</li><li><a class="action showtime" href="https://egy.voxcinemas.com/booking/0047-9">10:45pm </a></li>
</ol> </li></ol>
</div>
"""

SCENE_HTML = """<script>
window.SCENE_BRANCH_PROGRAM = {"branch":"cfc","week":["2026-12-16","2026-12-17","2026-12-19"],"film":{"id":"x","slug":"avengers-doomsday-infinity-vision-sx-4dx","days":{
"2026-12-16":[{"format":"Standard","variant":"","times":["5:15 PM","8:30 PM","12:00 AM"],"event_ids":{},"seats":{"5:15 PM":{"cap":212,"sold":false,"left":100},"8:30 PM":{"cap":212,"sold":false,"left":7},"12:00 AM":{"cap":212,"sold":false,"left":200}}}],
"2026-12-17":[{"format":"ScreenX","variant":"","times":["8:00 PM","9:30 PM"],"event_ids":{},"seats":{"8:00 PM":{"cap":150,"sold":false,"left":80},"9:30 PM":{"cap":150,"sold":false,"left":150}}},
               {"format":"Premiere","variant":"","times":["6:00 PM"],"event_ids":{},"seats":{"6:00 PM":{"cap":40,"sold":true,"left":0}}}],
"2026-12-19":[{"format":"Standard","variant":"","times":["10:30 AM","12:00 AM"],"event_ids":{},"seats":{"10:30 AM":{"cap":212,"sold":false,"left":60},"12:00 AM":{"cap":212,"sold":false,"left":53}}}]
},"eventsCount":3},"related":[{"a":"b}"}]};
</script>"""


def test_rules():
    wed, thu, fri = date(2026, 12, 16), date(2026, 12, 17), date(2026, 12, 18)
    assert not w.matches_rules(wed, "6:00pm")
    assert w.matches_rules(wed, "6:15pm")
    assert w.matches_rules(wed, "9:00 PM")
    assert not w.matches_rules(wed, "9:15pm")
    assert w.matches_rules(thu, "6:00 PM")
    assert not w.matches_rules(thu, "12:00 AM")
    assert w.matches_rules(fri, "10:00am") and w.matches_rules(fri, "12:00 AM")
    assert w.matches_rules(date(2026, 12, 20), "7:15pm")  # Sunday


def test_vox():
    dates, shows = w.parse_vox_page(VOX_HTML, "City Centre Almaza")
    assert dates == ["20261217", "20261218"]
    avail = [(s["format"], s["time"]) for s in shows if s["available"]]
    assert avail == [("Standard", "10:00am"), ("Standard", "7:00pm"), ("Standard", "10:45pm")]
    assert len(shows) == 6


def test_scene():
    prog = w.extract_scene_program(SCENE_HTML)
    res = w.parse_scene_program(prog, "URL")
    got = sorted((r["date"], r["time"], r["format"]) for r in res)
    # Wed 8:30 only 7/212 free -> skipped; 5:15 too early; 12AM too late
    # Thu 8:00 ScreenX ok; 9:30 too late; Premiere sold
    # Sat everything ok (53/212 = 25%)
    assert got == [("2026-12-17", "8:00 PM", "ScreenX"),
                   ("2026-12-19", "10:30 AM", "Standard"),
                   ("2026-12-19", "12:00 AM", "Standard")], got


if __name__ == "__main__":
    test_rules(); test_vox(); test_scene(); print("all tests passed")
